"""Use-cases for the demo flow.

P0 writes the capsule. P1 reproduces, diagnoses, and answers A2A.
P2 approves and runs the local comparison, then writes the handoff card.
Nothing here sets root_cause except confirm_root_cause.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone

from sil_core.errors import PlatformError
from sil_core.orm import A2ARequest, AuditEvent, Capsule, Experiment, Handoff, Hypothesis, Revision, Snapshot
from sil_core.rules import STATE_LABELS, assert_can_confirm, assert_transition
from p0_capsule.package import build_package, canonical_hash
from p0_capsule.store import camera_object_key, capsule_object_key, raw_log_key
from p1_investigation.diagnosis import DiagnosisOrchestrator
from p1_investigation.policy import PRESIGN_TTL_SECONDS, PolicyInput, catalog_from_document, evaluate
from p1_investigation.reproduction import reproduce
from p2_verification.handoff import assemble_card
from p2_verification.runner import EsminiRunner, LocalKinematicRunner
from p3_enterprise.ports import LogOnlyNotifier
from sim_stack import esmini_aeb
from sim_stack.aeb import generate_log


class InvestigationService:
    def __init__(self, session_factory, store, esmini_home: str | None = None, llm: dict | None = None):
        self.Session = session_factory
        self.llm = llm if llm and llm.get("api_key") else None
        self.store = store
        self.esmini = esmini_aeb.esmini_home(esmini_home)
        self.runner = EsminiRunner(str(self.esmini)) if self.esmini else LocalKinematicRunner()
        self.notifier = LogOnlyNotifier()

    def ingest_fixture(self, *, tenant_id: str, project_id: str, actor: str) -> dict:
        if self.esmini is None:
            log = generate_log()
            return self._tx(lambda session: self._ingest(session, log, tenant_id, project_id, actor))
        # The SIL side: the same scenario, headless, as the cloud job would run it.
        log = esmini_aeb.run_isolated(planning="buggy", home=self.esmini)
        source = {
            "kind": "esmini",
            "simulator": log.manifest["simulator"],
            "sample": False,
            "label": "SIL 실행 (esmini 헤드리스, 클라우드 잡 대역)",
        }
        scenario = {
            "format": log.manifest["scenario_format"],
            "file": log.manifest["scenario_file"],
            "road": log.manifest["road_file"],
            "xosc": esmini_aeb.scenario_xosc(cut_in_distance_m=log.manifest["cut_in_distance_m"]),
        }
        return self._tx(lambda session: self._ingest(session, log, tenant_id, project_id, actor, source=source, scenario=scenario))

    def open_viewer(self, capsule_id: str, *, planning: str, actor: str) -> dict:
        if self.esmini is None:
            raise PlatformError("esmini_missing", "이 머신에 esmini가 없다. ESMINI_HOME을 두고 API를 다시 띄운다.", 409)

        def _timing(session):
            from backend import timing_flow

            capsule = self._capsule(session, capsule_id)
            document = self._revision(session, capsule).document
            if document.get("source", {}).get("kind") != "timing":
                return None
            out = timing_flow.open_viewer(self, document, planning)
            self._audit(session, capsule.id, actor, "OpenViewer", out)
            return {"opened": True, **out}

        opened = self._tx(_timing)
        if opened is not None:
            return opened
        if planning not in esmini_aeb.PLANNING:
            raise PlatformError("bad_planning", "planning은 buggy 또는 reference", 400)

        def _open(session):
            capsule = self._capsule(session, capsule_id)
            pid = esmini_aeb.open_viewer(planning=planning, home=self.esmini)
            self._audit(session, capsule.id, actor, "OpenViewer", {"planning": planning, "pid": pid})
            return {"opened": True, "planning": planning, "pid": pid,
                    "command": f"py -m sim_stack.esmini_aeb --play --planning {planning}"}

        return self._tx(_open)

    def ingest_cloud_sil(self, *, tenant_id: str, project_id: str, actor: str, workload: str = "cloud_contention") -> dict:
        from backend import timing_flow

        def _ingest(session):
            capsule = timing_flow.ingest(self, session, tenant_id=tenant_id, project_id=project_id, actor=actor, now=_now(),
                                         workload=workload)
            session.flush()
            return self._detail(session, capsule)

        return self._tx(_ingest)

    def ingest_carla(self, *, tenant_id: str, project_id: str, actor: str) -> dict:
        return self._tx(lambda session: self._ingest_carla(session, tenant_id, project_id, actor))

    def list_capsules(self, tenant_id: str | None) -> list[dict]:
        def _read(session):
            query = session.query(Capsule).order_by(Capsule.created_at.desc())
            if tenant_id:
                query = query.filter(Capsule.tenant_id == tenant_id)
            return [self._summary(session, row) for row in query.all()]

        return self._tx(_read, write=False)

    def get_capsule(self, capsule_id: str) -> dict:
        return self._tx(lambda session: self._detail(session, self._capsule(session, capsule_id)), write=False)

    def get_revision(self, capsule_id: str, number: int) -> dict:
        def _read(session):
            capsule = self._capsule(session, capsule_id)
            revision = (
                session.query(Revision)
                .filter_by(capsule_id=capsule.id, revision=number)
                .one_or_none()
            )
            if revision is None:
                raise PlatformError("not_found", "revision이 없다", 404)
            return {"revision": number, "document": revision.document}

        return self._tx(_read, write=False)

    def package(self, capsule_id: str) -> dict:
        def _read(session):
            capsule = self._capsule(session, capsule_id)
            revision = self._revision(session, capsule)
            url = self.store.presign(revision.s3_key, PRESIGN_TTL_SECONDS)
            return {
                "capsule_id": capsule.id,
                "revision": revision.revision,
                "document": revision.document,
                "presigned_url": url,
                "expires_in": PRESIGN_TTL_SECONDS,
                "note": "개발자에게 넘기는 증거 패키지. URL은 15분.",
            }

        return self._tx(_read, write=False)

    def reproduce(self, capsule_id: str, actor: str) -> dict:
        return self._tx(lambda session: self._reproduce(session, capsule_id, actor))

    def diagnose(self, capsule_id: str, actor: str) -> dict:
        return self._tx(lambda session: self._diagnose(session, capsule_id, actor))

    def request_a2a(self, capsule_id: str, body: dict) -> dict:
        return self._tx(lambda session: self._request_a2a(session, capsule_id, body))

    def resolve_a2a(self, request_id: str, *, approved: bool, actor: str) -> dict:
        return self._tx(lambda session: self._resolve_a2a(session, request_id, approved, actor))

    def resolve_experiment(self, experiment_id: str, *, approved: bool, actor: str) -> dict:
        return self._tx(lambda session: self._resolve_experiment(session, experiment_id, approved, actor))

    def run_experiment(self, experiment_id: str, actor: str) -> dict:
        return self._tx(lambda session: self._run_experiment(session, experiment_id, actor))

    def build_handoff(self, capsule_id: str, actor: str) -> dict:
        return self._tx(lambda session: self._build_handoff(session, capsule_id, actor))

    def accept_handoff(self, handoff_id: str, actor: str) -> dict:
        return self._tx(lambda session: self._accept_handoff(session, handoff_id, actor))

    def confirm_root_cause(self, capsule_id: str, *, hypothesis_id: str, acknowledge: bool, actor: str) -> dict:
        return self._tx(
            lambda session: self._confirm(session, capsule_id, hypothesis_id, acknowledge, actor)
        )

    def _ingest(self, session, log, tenant_id: str, project_id: str, actor: str,
                source: dict | None = None, scenario: dict | None = None) -> dict:
        capsule_id = str(uuid.uuid4())
        owner = "sil-team"
        raw_key = raw_log_key(tenant_id, capsule_id)
        cam_key = camera_object_key(tenant_id, capsule_id)
        object_key = capsule_object_key(tenant_id, capsule_id, 1)
        package = build_package(
            log.messages,
            manifest=log.manifest,
            capsule_id=capsule_id,
            tenant_id=tenant_id,
            project_id=project_id,
            owner=owner,
            revision=1,
            duration_s=log.duration_s,
        )
        document = package.document
        if source is not None:
            document["source"] = source
        if scenario is not None:
            document["scenario"] = scenario
        document["artifact_uris"] = {
            "raw_log": self.store.uri(raw_key),
            "capsule": self.store.uri(object_key),
            "raw_camera": self.store.uri(cam_key),
        }
        raw_doc = {
            "format": "mcap-like-json",
            "note": "Synthetic stand-in for an MCAP log. TODO(P2): write a real MCAP from the Batch job.",
            "messages": log.messages,
            "manifest": log.manifest,
            "failure_time_s": log.failure_time_s,
            "duration_s": log.duration_s,
        }
        self.store.put_json(raw_key, raw_doc)
        self.store.put_json(object_key, document)
        self.store.put_bytes(cam_key, b'{"note":"confidential camera placeholder, not a video"}')
        now = _now()
        capsule = Capsule(
            id=capsule_id,
            tenant_id=tenant_id,
            project_id=project_id,
            status="investigating",
            owner=owner,
            baseline_run_id=log.manifest["baseline_run_id"],
            current_revision=1,
            root_cause_hypothesis_id=None,
            flow_state="DeliverPackage",
            raw_log_key=raw_key,
            created_at=now,
        )
        session.add(capsule)
        revision = self._add_revision(session, capsule, document, object_key, now)
        hypothesis = document["initial_hypothesis"]
        session.add(
            Hypothesis(
                id=str(uuid.uuid4()),
                capsule_id=capsule_id,
                dedupe_key="initial:signal",
                revision=1,
                target_module=hypothesis.get("target_module") or "unknown",
                statement=hypothesis["statement"],
                prediction=None,
                state="proposed",
                rationale="로그 관리 에이전트의 검증 전 초기 가설.",
                source="log_management_agent",
                evidence_topics=["planning.target_decel_mps2", "sim.required_decel_mps2"],
                created_at=now,
                updated_at=now,
            )
        )
        for state in ("IngestFailure", "SliceAndBacktrace", "BuildCapsule", "DeliverPackage"):
            self._audit(session, capsule_id, actor, state, {"revision_id": revision.id})
        session.flush()
        return self._detail(session, capsule)

    def _ingest_carla(self, session, tenant_id: str, project_id: str, actor: str) -> dict:
        from carla_capture.extract import build_document, default_run_dir, load_run

        run = load_run(default_run_dir())
        capsule_id = str(uuid.uuid4())
        owner = "sil-team"
        document = build_document(
            run, capsule_id=capsule_id, tenant_id=tenant_id, project_id=project_id, owner=owner
        )
        object_key = capsule_object_key(tenant_id, capsule_id, 1)
        document["artifact_uris"] = {"capsule": self.store.uri(object_key), "run": str(run["root"])}
        self.store.put_json(object_key, document)
        now = _now()
        capsule = Capsule(
            id=capsule_id,
            tenant_id=tenant_id,
            project_id=project_id,
            status="investigating",
            owner=owner,
            baseline_run_id=document["baseline_run_id"],
            current_revision=1,
            root_cause_hypothesis_id=None,
            flow_state="DeliverPackage",
            raw_log_key=object_key,
            created_at=now,
        )
        session.add(capsule)
        self._add_revision(session, capsule, document, object_key, now)
        session.add(
            Hypothesis(
                id=str(uuid.uuid4()),
                capsule_id=capsule_id,
                dedupe_key="initial:signal",
                revision=1,
                target_module="planning",
                statement=document["initial_hypothesis"]["statement"],
                prediction=document["diagnosis"]["next_hypothesis"],
                state="proposed",
                rationale="로그 관리 에이전트가 고른 검증 전 가설.",
                source="log_management_agent",
                evidence_topics=["lane_offset_m", "tracking_error_m", "steer_applied_rad"],
                created_at=now,
                updated_at=now,
            )
        )
        for module in document["diagnosis"]["modules"]:
            session.add(
                Hypothesis(
                    id=str(uuid.uuid4()),
                    capsule_id=capsule_id,
                    dedupe_key=f"cause:{module['key']}",
                    revision=1,
                    target_module=module["key"],
                    statement=module["finding"],
                    prediction=document["diagnosis"]["next_hypothesis"] if module["key"] == "planning" else None,
                    state=module["state"],
                    rationale=module["finding"],
                    source="diagnosis_orchestrator",
                    evidence_topics=["lane_offset_m", "steer_applied_rad"],
                    created_at=now,
                    updated_at=now,
                )
            )
        for state in ("IngestFailure", "SliceAndBacktrace", "BuildCapsule", "DeliverPackage"):
            self._audit(session, capsule_id, actor, state, {"source": "carla"})
        session.flush()
        return self._detail(session, capsule)

    def _reproduce_carla(self, session, capsule, revision, actor: str) -> dict:
        from carla_capture.extract import default_run_dir
        from p1_investigation.carla_reproduction import CarlaReproductionAgent

        failure = float(revision.document["failure_context"]["failure_time_s"])
        report = CarlaReproductionAgent(self.esmini).run(default_run_dir(), failure_time_s=failure)
        labels = {"reproduced": "재현됨", "reproduced_shifted": "시점 차이", "not_reproduced": "재현 안 됨", "blocked": "입력 부족"}
        result = {
            "summary": report.summary,
            "variability": labels[report.verdict],
            "implementation": report.implementation,
            "agent": "reproduction_agent",
            "reproduction_verdict": report.verdict,
            "comparison": report.comparison,
            "steps": [{"tool": s.tool, "summary": s.summary} for s in report.steps],
            "gaps": report.gaps,
        }
        row = session.query(Experiment).filter_by(capsule_id=capsule.id, dedupe_key="repro:carla-esmini").one_or_none()
        status = "blocked" if report.verdict == "blocked" else "succeeded"
        verdict = None if report.verdict in ("blocked", "not_reproduced") else "fail"
        if row is None:
            session.add(Experiment(
                id=str(uuid.uuid4()), capsule_id=capsule.id, hypothesis_id=None, parent_experiment_id=None,
                snapshot_id=self._snapshot_id(session, revision), dedupe_key="repro:carla-esmini",
                name="esmini-closed-loop-rerun", mode="open_loop",
                changeset={"simulator": "esmini", "stack": "vendored MPC→LQR", "fault": "as recorded"},
                execution_status=status, verdict=verdict, approval_status="not_required", task_token=None,
                result=result, phase="P1", created_at=_now(),
            ))
        else:
            row.execution_status, row.verdict, row.result = status, verdict, result
        capsule.flow_state = "Reproduce"
        self._audit(session, capsule.id, actor, "Reproduce", {"agent": "reproduction_agent", "verdict": report.verdict})
        for request in report.requests:
            self._request_a2a(session, capsule.id, {
                **request, "actor": actor, "actor_roles": ["evidence:read"], "tenant_id": capsule.tenant_id,
            })
        session.flush()
        return self._detail(session, capsule)

    def _reproduce(self, session, capsule_id: str, actor: str) -> dict:
        capsule = self._capsule(session, capsule_id)
        revision = self._revision(session, capsule)
        if revision.document.get("source", {}).get("kind") == "timing":
            from backend import timing_flow

            timing_flow.reproduce(self, session, capsule, revision, actor)
            session.flush()
            return self._detail(session, capsule)
        if revision.document.get("source", {}).get("kind") == "carla":
            if self.esmini is None:
                raise PlatformError(
                    "carla_rerun",
                    "이 머신에 esmini가 없다. ESMINI_HOME을 두면 재현 에이전트가 esmini에서 다시 돌린다.",
                    409,
                )
            return self._reproduce_carla(session, capsule, revision, actor)
        remote = self.store.get_json(revision.s3_key)
        replay, implementation = None, "deterministic-stand-in"
        if revision.document.get("source", {}).get("kind") == "esmini" and self.esmini is not None:
            home = self.esmini

            def replay():
                return esmini_aeb.run_isolated(planning="buggy", home=home).failure_time_s

            implementation = f"{self.runner.implementation} closed-loop (로컬)"
        report = reproduce(
            revision.document,
            stored_signals_sha256=revision.document["signals_sha256"],
            object_sha256=canonical_hash(remote["signals"]),
            replay=replay,
            implementation=implementation,
        )
        existing = (
            session.query(Experiment)
            .filter_by(capsule_id=capsule.id, dedupe_key="repro:aeb-137")
            .one_or_none()
        )
        now = _now()
        if existing is None:
            session.add(
                Experiment(
                    id=str(uuid.uuid4()),
                    capsule_id=capsule.id,
                    hypothesis_id=None,
                    parent_experiment_id=None,
                    snapshot_id=self._snapshot_id(session, revision),
                    dedupe_key="repro:aeb-137",
                    name="open-loop-replay",
                    mode="open_loop",
                    changeset={"module": "planning", "image": "recorded"},
                    execution_status="succeeded" if not report.execution_error else "failed",
                    verdict=None if report.execution_error else "fail",
                    approval_status="not_required",
                    task_token=None,
                    result=_report_dict(report),
                    phase="P1",
                    created_at=now,
                )
            )
        capsule.flow_state = "Reproduce"
        self._audit(session, capsule.id, actor, "Reproduce", {"summary": report.summary})
        for suggestion in report.suggestions:
            self._request_a2a(
                session,
                capsule.id,
                {
                    "topic": suggestion.topic,
                    "t_start": suggestion.t_start,
                    "t_end": suggestion.t_end,
                    "reason": suggestion.reason,
                    "requester": suggestion.requester,
                    "actor": actor,
                    "actor_roles": ["evidence:read"],
                    "tenant_id": capsule.tenant_id,
                },
            )
        session.flush()
        return self._detail(session, capsule)

    def _diagnose(self, session, capsule_id: str, actor: str) -> dict:
        capsule = self._capsule(session, capsule_id)
        revision = self._revision(session, capsule)
        if revision.document.get("source", {}).get("kind") == "carla":
            return self._detail(session, capsule)
        if revision.document.get("source", {}).get("kind") == "timing":
            from backend import timing_flow

            timing_flow.diagnose(self, session, capsule, revision, actor)
            session.flush()
            return self._detail(session, capsule)
        report = DiagnosisOrchestrator().run(revision.document)
        if report.root_cause is not None:
            raise PlatformError("root_cause_set_by_agent", "원인 분석 에이전트는 root_cause를 세팅하지 않는다", 500)
        now = _now()
        for finding in report.findings:
            self._apply_finding(session, capsule, finding, revision.revision, now)
        parent = (
            session.query(Experiment)
            .filter_by(capsule_id=capsule.id, dedupe_key="repro:aeb-137")
            .one_or_none()
        )
        for proposal in report.proposals:
            self._ensure_proposal(session, capsule, revision, proposal, parent, now)
        capsule.flow_state = "WaitForGpuApproval" if report.proposals else "Diagnose"
        self._audit(session, capsule.id, actor, "Diagnose", {"modules": [item.module for item in report.findings]})
        if report.proposals:
            self._audit(session, capsule.id, actor, "DesignExperiment", {"count": len(report.proposals)})
            self._audit(session, capsule.id, actor, "WaitForGpuApproval", {})
        session.flush()
        return self._detail(session, capsule)

    def _request_a2a(self, session, capsule_id: str, body: dict) -> dict:
        capsule = self._capsule(session, capsule_id)
        duplicate = (
            session.query(A2ARequest)
            .filter_by(
                capsule_id=capsule.id,
                topic=body["topic"],
                t_start=float(body["t_start"]),
                t_end=float(body["t_end"]),
            )
            .filter(A2ARequest.status.in_(["pending", "fulfilled", "unavailable"]))
            .one_or_none()
        )
        if duplicate is not None:
            return self._detail(session, capsule)
        revision = self._revision(session, capsule)
        decision = evaluate(
            PolicyInput(
                tenant_id=body.get("tenant_id") or capsule.tenant_id,
                capsule_tenant_id=capsule.tenant_id,
                actor_roles=tuple(body.get("actor_roles") or []),
                topic=body["topic"],
                t_start=float(body["t_start"]),
                t_end=float(body["t_end"]),
            ),
            catalog_from_document(revision.document),
        )
        now = _now()
        row = A2ARequest(
            id=str(uuid.uuid4()),
            capsule_id=capsule.id,
            requester=body.get("requester") or "developer",
            topic=body["topic"],
            t_start=float(body["t_start"]),
            t_end=float(body["t_end"]),
            reason=body.get("reason") or "",
            decision=decision.decision,
            decision_reason=decision.reason,
            status="pending",
            task_token=None,
            presigned_url=None,
            expires_in=None,
            resulting_revision=None,
            actor=body.get("actor") or "developer",
            detail={},
            created_at=now,
        )
        session.add(row)
        session.flush()
        self._audit(
            session,
            capsule.id,
            row.actor,
            "PolicyCheck",
            {"topic": row.topic, "decision": decision.decision, "reason": decision.reason, "request_id": row.id},
        )
        if decision.decision == "deny":
            row.status = "denied"
            capsule.flow_state = "RecordPolicyDenial"
            self._audit(session, capsule.id, row.actor, "RecordPolicyDenial", {"request_id": row.id})
        elif decision.decision == "needs_approval":
            row.task_token = secrets.token_urlsafe(18)
            row.status = "pending"
            capsule.flow_state = "WaitForDataApproval"
            self._audit(
                session,
                capsule.id,
                row.actor,
                "WaitForDataApproval",
                {"request_id": row.id, "task_token": row.task_token},
            )
        else:
            self._fulfill(session, capsule, row, actor=row.actor)
        session.flush()
        return self._detail(session, capsule)

    def _resolve_a2a(self, session, request_id: str, approved: bool, actor: str) -> dict:
        row = session.get(A2ARequest, request_id)
        if row is None:
            raise PlatformError("not_found", "A2A 요청이 없다", 404)
        if row.status != "pending" or not row.task_token:
            raise PlatformError("already_resolved", "이미 처리된 A2A 요청이다", 409)
        capsule = self._capsule(session, row.capsule_id)
        if not approved:
            row.status = "denied"
            row.detail = {"resolved_by": actor}
            capsule.flow_state = "RecordPolicyDenial"
            self._audit(session, capsule.id, actor, "RecordPolicyDenial", {"request_id": row.id})
            return self._detail(session, capsule)
        catalog = catalog_from_document(self._revision(session, capsule).document)
        entry = next((item for item in catalog if item.topic == row.topic), None)
        if entry is None:
            row.status = "unavailable"
            row.presigned_url = None
            row.detail = {"resolved_by": actor, "note": "승인됐지만 원본 기록이 없다"}
            self._audit(session, capsule.id, actor, "RecordPolicyDenial", {"request_id": row.id, "unavailable": True})
            return self._detail(session, capsule)
        self._fulfill(session, capsule, row, actor=actor)
        return self._detail(session, capsule)

    def _fulfill(self, session, capsule: Capsule, row: A2ARequest, actor: str) -> None:
        previous = self._revision(session, capsule)
        if previous.document.get("source", {}).get("kind") == "carla":
            self._fulfill_carla(session, capsule, previous, row, actor)
            return
        now = _now()
        next_revision = capsule.current_revision + 1
        if row.topic in {"raw.camera", "raw.lidar"}:
            document = _clone(previous.document)
            document["revision"] = next_revision
            document["evidence"] = list(document["evidence"]) + [
                {
                    "topic": row.topic,
                    "module": "sensor",
                    "unit": "blob",
                    "clock_domain": "sensor",
                    "t_start": row.t_start,
                    "t_end": row.t_end,
                    "sample_count": 0,
                    "sha256": None,
                    "reason": "confidential object attached after approval",
                }
            ]
            document["provenance"] = {
                **document.get("provenance", {}),
                "extended_from_revision": previous.revision,
                "a2a_request_id": row.id,
            }
            object_key = capsule_object_key(capsule.tenant_id, capsule.id, next_revision)
            document["artifact_uris"] = {
                **document.get("artifact_uris", {}),
                "capsule": self.store.uri(object_key),
            }
            self.store.put_json(object_key, document)
            url = self.store.presign(camera_object_key(capsule.tenant_id, capsule.id), PRESIGN_TTL_SECONDS)
        else:
            raw = self.store.get_json(capsule.raw_log_key)
            package = build_package(
                raw["messages"],
                manifest=raw["manifest"],
                capsule_id=capsule.id,
                tenant_id=capsule.tenant_id,
                project_id=capsule.project_id,
                owner=capsule.owner,
                revision=next_revision,
                t_start=row.t_start,
                t_end=row.t_end,
                duration_s=raw["duration_s"],
                frozen_hypothesis=previous.document["initial_hypothesis"],
                provenance_extra={
                    "extended_from_revision": previous.revision,
                    "a2a_request_id": row.id,
                    "a2a_topic": row.topic,
                },
            )
            document = package.document
            for key in ("source", "scenario"):
                if key in previous.document:
                    document[key] = previous.document[key]
            object_key = capsule_object_key(capsule.tenant_id, capsule.id, next_revision)
            document["artifact_uris"] = {
                "raw_log": self.store.uri(capsule.raw_log_key),
                "capsule": self.store.uri(object_key),
                "raw_camera": self.store.uri(camera_object_key(capsule.tenant_id, capsule.id)),
            }
            self.store.put_json(object_key, document)
            url = self.store.presign(object_key, PRESIGN_TTL_SECONDS)
        self._add_revision(session, capsule, document, object_key, now)
        capsule.current_revision = next_revision
        capsule.flow_state = "AttachRevision"
        row.status = "fulfilled"
        row.presigned_url = url
        row.expires_in = PRESIGN_TTL_SECONDS
        row.resulting_revision = next_revision
        row.detail = {"resolved_by": actor}
        self._audit(session, capsule.id, actor, "IssuePresignedUrl", {"request_id": row.id, "expires_in": PRESIGN_TTL_SECONDS})
        self._audit(session, capsule.id, actor, "AttachRevision", {"revision": next_revision})

    def _fulfill_carla(self, session, capsule: Capsule, previous: Revision, row: A2ARequest, actor: str) -> None:
        from carla_capture.extract import build_document, load_run

        now = _now()
        next_revision = capsule.current_revision + 1
        run = load_run(previous.document["artifact_uris"]["run"])
        extra = [lane["topic"] for lane in previous.document["trace"]["lanes"]]
        if row.topic not in extra and row.topic != "raw.camera":
            extra.append(row.topic)
        document = build_document(
            run,
            capsule_id=capsule.id,
            tenant_id=capsule.tenant_id,
            project_id=capsule.project_id,
            owner=capsule.owner,
            revision=next_revision,
            extra_lanes=extra,
        )
        document["initial_hypothesis"] = previous.document["initial_hypothesis"]
        document["provenance"] = {
            **document["provenance"],
            "extended_from_revision": previous.revision,
            "a2a_request_id": row.id,
            "a2a_topic": row.topic,
        }
        if row.topic == "raw.camera":
            document["camera"] = {**document["camera"], "released": True}
        object_key = capsule_object_key(capsule.tenant_id, capsule.id, next_revision)
        document["artifact_uris"] = {"capsule": self.store.uri(object_key), "run": str(run["root"])}
        self.store.put_json(object_key, document)
        self._add_revision(session, capsule, document, object_key, now)
        capsule.current_revision = next_revision
        capsule.flow_state = "AttachRevision"
        row.status = "fulfilled"
        row.presigned_url = self.store.presign(object_key, PRESIGN_TTL_SECONDS)
        row.expires_in = PRESIGN_TTL_SECONDS
        row.resulting_revision = next_revision
        row.detail = {"resolved_by": actor}
        self._audit(session, capsule.id, actor, "IssuePresignedUrl", {"request_id": row.id, "expires_in": PRESIGN_TTL_SECONDS})
        self._audit(session, capsule.id, actor, "AttachRevision", {"revision": next_revision})

    def _resolve_experiment(self, session, experiment_id: str, approved: bool, actor: str) -> dict:
        experiment = self._experiment(session, experiment_id)
        capsule = self._capsule(session, experiment.capsule_id)
        if experiment.approval_status != "pending":
            raise PlatformError("already_resolved", "이미 처리된 실행 승인이다", 409)
        if not approved:
            experiment.approval_status = "denied"
            experiment.execution_status = "cancelled"
            experiment.verdict = None
            self._audit(session, capsule.id, actor, "WaitForGpuApproval", {"approved": False, "experiment_id": experiment.id})
            return self._detail(session, capsule)
        experiment.approval_status = "approved"
        experiment.result = {**(experiment.result or {}), "approved_by": actor}
        hypothesis = session.get(Hypothesis, experiment.hypothesis_id) if experiment.hypothesis_id else None
        # Two experiments can test one hypothesis; once supported it stays supported.
        if hypothesis is not None and hypothesis.state in ("proposed", "inconclusive"):
            assert_transition(hypothesis.state, "testing")
            hypothesis.state = "testing"
            hypothesis.updated_at = _now()
            hypothesis.rationale = "비교 실험을 승인했다. 실험 중."
        capsule.flow_state = "WaitForGpuApproval"
        self._audit(session, capsule.id, actor, "WaitForGpuApproval", {"approved": True, "experiment_id": experiment.id})
        return self._detail(session, capsule)

    def _run_experiment(self, session, experiment_id: str, actor: str) -> dict:
        experiment = self._experiment(session, experiment_id)
        capsule = self._capsule(session, experiment.capsule_id)
        if experiment.approval_status != "approved":
            raise PlatformError(
                "approval_required",
                "GPU 재실행은 개발자 승인(task token) 전에는 시작하지 않는다",
                409,
            )
        if experiment.execution_status != "succeeded" and (experiment.changeset or {}).get("kind") == "timing":
            from backend import timing_flow

            timing_flow.run_experiment(self, session, capsule, experiment, actor)
        elif experiment.execution_status != "succeeded":
            outcome = self.runner.run(experiment.changeset)
            experiment.execution_status = outcome["execution_status"]
            experiment.verdict = outcome["verdict"]
            experiment.result = {**(experiment.result or {}), **outcome}
            hypothesis = session.get(Hypothesis, experiment.hypothesis_id) if experiment.hypothesis_id else None
            if hypothesis is not None and outcome["verdict"] == "pass":
                assert_transition(hypothesis.state, "supported")
                hypothesis.state = "supported"
                hypothesis.updated_at = _now()
                hypothesis.rationale = (
                    "판단만 참조 버전으로 바꿨을 때 요구사항이 PASS. 초기 원인 후보이며 root_cause는 아니다."
                )
            elif hypothesis is not None and outcome["verdict"] == "fail" and hypothesis.state == "testing":
                assert_transition(hypothesis.state, "rejected")
                hypothesis.state = "rejected"
                hypothesis.updated_at = _now()
            capsule.flow_state = "UpdateHypotheses"
            self._audit(session, capsule.id, actor, "RunSimulation", {"experiment_id": experiment.id, "implementation": outcome["implementation"]})
            self._audit(session, capsule.id, actor, "UpdateHypotheses", {"verdict": outcome["verdict"]})
        if capsule.root_cause_hypothesis_id is not None:
            raise PlatformError("root_cause_set_by_agent", "실험 결과가 root_cause를 세팅했다", 500)
        return self._detail(session, capsule)

    def _build_handoff(self, session, capsule_id: str, actor: str) -> dict:
        capsule = self._capsule(session, capsule_id)
        swap = (
            session.query(Experiment)
            .filter_by(capsule_id=capsule.id, dedupe_key="compare:planning-reference")
            .one_or_none()
        )
        if swap is not None and swap.execution_status != "succeeded":
            raise PlatformError("experiment_pending", "비교 실험이 끝나기 전에는 인계 카드를 만들지 않는다", 409)
        revision = self._revision(session, capsule)
        hypotheses = session.query(Hypothesis).filter_by(capsule_id=capsule.id).all()
        experiments = session.query(Experiment).filter_by(capsule_id=capsule.id).all()
        card = assemble_card(document=revision.document, hypotheses=hypotheses, experiments=experiments)
        if revision.document.get("source", {}).get("kind") == "carla":
            card = {**card, **_carla_handoff_sections(revision.document)}
        if revision.document.get("source", {}).get("kind") == "timing":
            from backend import timing_flow

            card = {**card, **timing_flow.handoff_sections(revision.document, experiments)}
        receipts = [
            self.notifier.send(channel, {"capsule_id": capsule.id, "to_team": card["to_team"]})
            for channel in ("jira", "slack")
        ]
        now = _now()
        handoff = Handoff(
            id=str(uuid.uuid4()),
            capsule_id=capsule.id,
            revision=revision.revision,
            from_owner=capsule.owner,
            to_owner=card["to_team"],
            document=card,
            acceptance_status="pending",
            notification={"receipts": receipts},
            created_at=now,
        )
        session.add(handoff)
        capsule.status = "handed_off"
        capsule.flow_state = "NotifyCollaborators"
        self._audit(session, capsule.id, actor, "BuildHandoff", {"handoff_id": handoff.id})
        self._audit(session, capsule.id, actor, "NotifyCollaborators", {"delivered": False})
        session.flush()
        return self._detail(session, capsule)

    def _accept_handoff(self, session, handoff_id: str, actor: str) -> dict:
        handoff = session.get(Handoff, handoff_id)
        if handoff is None:
            raise PlatformError("not_found", "인계 카드가 없다", 404)
        handoff.acceptance_status = "accepted"
        handoff.document = {**handoff.document, "acceptance_status": "accepted", "accepted_by": actor}
        capsule = self._capsule(session, handoff.capsule_id)
        capsule.status = "accepted"
        self._audit(session, capsule.id, actor, "NotifyCollaborators", {"accepted": True, "handoff_id": handoff.id})
        return self._detail(session, capsule)

    def _confirm(self, session, capsule_id: str, hypothesis_id: str, acknowledge: bool, actor: str) -> dict:
        capsule = self._capsule(session, capsule_id)
        hypothesis = session.get(Hypothesis, hypothesis_id)
        if hypothesis is None or hypothesis.capsule_id != capsule.id:
            raise PlatformError("not_found", "가설이 없다", 404)
        assert_can_confirm(state=hypothesis.state, acknowledge=acknowledge)
        capsule.root_cause_hypothesis_id = hypothesis.id
        capsule.root_cause_confirmed_by = actor
        capsule.root_cause_confirmed_at = _now()
        self._audit(session, capsule.id, actor, "UpdateHypotheses", {"root_cause_confirmed": hypothesis.id})
        return self._detail(session, capsule)

    def _apply_finding(self, session, capsule, finding, revision: int, now) -> None:
        row = (
            session.query(Hypothesis)
            .filter_by(capsule_id=capsule.id, dedupe_key=finding.dedupe_key)
            .one_or_none()
        )
        if row is None:
            session.add(
                Hypothesis(
                    id=str(uuid.uuid4()),
                    capsule_id=capsule.id,
                    dedupe_key=finding.dedupe_key,
                    revision=revision,
                    target_module=finding.module,
                    statement=finding.statement,
                    prediction=finding.prediction,
                    state=finding.state,
                    rationale=finding.rationale,
                    source="diagnosis_orchestrator",
                    evidence_topics=finding.evidence_topics,
                    created_at=now,
                    updated_at=now,
                )
            )
            return
        try:
            assert_transition(row.state, finding.state)
        except PlatformError:
            return
        row.state = finding.state
        row.rationale = finding.rationale
        row.revision = revision
        row.updated_at = now

    def _ensure_proposal(self, session, capsule, revision, proposal, parent, now) -> None:
        existing = (
            session.query(Experiment)
            .filter_by(capsule_id=capsule.id, dedupe_key=proposal.dedupe_key)
            .one_or_none()
        )
        if existing is not None:
            return
        hypothesis = (
            session.query(Hypothesis)
            .filter_by(capsule_id=capsule.id, dedupe_key=proposal.hypothesis_key)
            .one()
        )
        session.add(
            Experiment(
                id=str(uuid.uuid4()),
                capsule_id=capsule.id,
                hypothesis_id=hypothesis.id,
                parent_experiment_id=parent.id if parent is not None else None,
                snapshot_id=self._snapshot_id(session, revision),
                dedupe_key=proposal.dedupe_key,
                name=proposal.name,
                mode=proposal.mode,
                changeset=proposal.changeset,
                execution_status="queued",
                verdict=None,
                approval_status="pending",
                task_token=secrets.token_urlsafe(18),
                result={"phase": "P2", "implementation": "local-stub"},
                phase="P2",
                created_at=now,
            )
        )

    def _add_revision(self, session, capsule: Capsule, document: dict, object_key: str, now) -> Revision:
        revision = Revision(
            id=str(uuid.uuid4()),
            capsule_id=capsule.id,
            revision=document["revision"],
            document=document,
            s3_key=object_key,
            created_at=now,
        )
        session.add(revision)
        session.flush()
        session.add(
            Snapshot(
                id=str(uuid.uuid4()),
                revision_id=revision.id,
                document=document["manifest"],
                created_at=now,
            )
        )
        return revision

    def _audit(self, session, capsule_id: str, actor: str, state: str, detail: dict) -> None:
        session.add(
            AuditEvent(
                id=str(uuid.uuid4()),
                capsule_id=capsule_id,
                actor=actor,
                action=state,
                asl_state=state,
                detail=detail,
                created_at=_now(),
            )
        )

    def _detail(self, session, capsule: Capsule) -> dict:
        revision = self._revision(session, capsule)
        hypotheses = session.query(Hypothesis).filter_by(capsule_id=capsule.id).all()
        experiments = session.query(Experiment).filter_by(capsule_id=capsule.id).all()
        requests = session.query(A2ARequest).filter_by(capsule_id=capsule.id).all()
        handoff = (
            session.query(Handoff).filter_by(capsule_id=capsule.id).order_by(Handoff.created_at.desc()).first()
        )
        audits = (
            session.query(AuditEvent)
            .filter_by(capsule_id=capsule.id)
            .order_by(AuditEvent.created_at.asc())
            .all()
        )
        root = None
        if capsule.root_cause_hypothesis_id:
            root = capsule.root_cause_hypothesis_id
        return {
            "capsule": self._summary(session, capsule),
            "root_cause": root,
            "document": revision.document,
            "hypotheses": [_hypothesis(row) for row in hypotheses],
            "experiments": [_experiment(row) for row in experiments],
            "a2a": [_a2a(row) for row in requests],
            "handoff": _handoff(handoff) if handoff else None,
            "audit": [_audit(row) for row in audits],
        }

    def _summary(self, session, capsule: Capsule) -> dict:
        revision = self._revision(session, capsule)
        context = revision.document["failure_context"]
        return {
            "id": capsule.id,
            "tenant_id": capsule.tenant_id,
            "project_id": capsule.project_id,
            "status": capsule.status,
            "owner": capsule.owner,
            "baseline_run_id": capsule.baseline_run_id,
            "current_revision": capsule.current_revision,
            "flow_state": capsule.flow_state,
            "root_cause": capsule.root_cause_hypothesis_id,
            "root_cause_confirmed_by": capsule.root_cause_confirmed_by,
            "requirement_id": context["requirement_id"],
            "scenario_id": context["scenario_id"],
            "failure_time_s": context["failure_time_s"],
            "observed_behavior": context["observed_behavior"],
            "initial_module": revision.document["initial_hypothesis"].get("target_module"),
            "created_at": capsule.created_at.isoformat(),
        }

    def _capsule(self, session, capsule_id: str) -> Capsule:
        capsule = session.get(Capsule, capsule_id)
        if capsule is None:
            raise PlatformError("not_found", "캡슐이 없다", 404)
        return capsule

    def _revision(self, session, capsule: Capsule) -> Revision:
        revision = (
            session.query(Revision)
            .filter_by(capsule_id=capsule.id, revision=capsule.current_revision)
            .one()
        )
        return revision

    def _snapshot_id(self, session, revision: Revision) -> str | None:
        snapshot = session.query(Snapshot).filter_by(revision_id=revision.id).one_or_none()
        return snapshot.id if snapshot else None

    def _experiment(self, session, experiment_id: str) -> Experiment:
        experiment = session.get(Experiment, experiment_id)
        if experiment is None:
            raise PlatformError("not_found", "실험이 없다", 404)
        return experiment

    def _tx(self, fn, write: bool = True):
        session = self.Session()
        try:
            result = fn(session)
            if write:
                session.commit()
            return result
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


def _carla_handoff_sections(document: dict) -> dict:
    planning = next(item for item in document["diagnosis"]["modules"] if item["key"] == "planning")
    world_map = document.get("map") or {}
    actors = document.get("actors") or {}
    return {
        "to_team": "개발팀",
        "supported_hypothesis": {
            "state": planning["state"],
            "state_label": planning["state_label"],
            "text": document["diagnosis"]["next_hypothesis"],
        },
        "experiment_evidence": "같은 시드의 drift 제거 재실행은 아직 없다. CARLA가 있는 PC에서 run_capture.py를 한 번 더 돌린다.",
        "remaining_tasks": [
            "drift를 끄고 같은 경로를 다시 녹화한다.",
            "인계 시각 전후의 조향과 횡오차를 비교한다.",
            "원인 확정은 개발자가 한다.",
        ],
        "artifacts": [
            {"name": "관련 로그 및 그래프", "present": True},
            {"name": "환경 Manifest", "present": True, "detail": document.get("environment")},
            {"name": "재현 결과", "present": False},
            {"name": "가설 및 실험 기록", "present": True},
            {"name": "맵", "present": True, "detail": {"town": world_map.get("town"), "lanes": world_map.get("lanes"), "ego_route_points": len(world_map.get("ego_route") or []), "note": world_map.get("note")}},
            {"name": "주변 차량", "present": bool(actors.get("available")), "detail": actors.get("note"), "actors": actors.get("actors")},
        ],
    }


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clone(document: dict) -> dict:
    import json

    return json.loads(json.dumps(document))


def _report_dict(report) -> dict:
    return {
        "integrity_ok": report.integrity_ok,
        "execution_error": report.execution_error,
        "open_loop_match_ratio": report.open_loop_match_ratio,
        "sil_failure_time_s": report.sil_failure_time_s,
        "replay_failure_time_s": report.replay_failure_time_s,
        "runs": report.runs,
        "reproduced_runs": report.reproduced_runs,
        "variability": report.variability,
        "summary": report.summary,
        "implementation": report.implementation,
        "suggestions": [
            {"topic": item.topic, "t_start": item.t_start, "t_end": item.t_end, "reason": item.reason}
            for item in report.suggestions
        ],
    }


def _hypothesis(row: Hypothesis) -> dict:
    return {
        "id": row.id,
        "dedupe_key": row.dedupe_key,
        "revision": row.revision,
        "target_module": row.target_module,
        "statement": row.statement,
        "prediction": row.prediction,
        "state": row.state,
        "state_label": STATE_LABELS.get(row.state, row.state),
        "rationale": row.rationale,
        "source": row.source,
        "evidence_topics": row.evidence_topics,
    }


def _experiment(row: Experiment) -> dict:
    return {
        "id": row.id,
        "dedupe_key": row.dedupe_key,
        "hypothesis_id": row.hypothesis_id,
        "parent_experiment_id": row.parent_experiment_id,
        "name": row.name,
        "mode": row.mode,
        "changeset": row.changeset,
        "execution_status": row.execution_status,
        "verdict": row.verdict,
        "approval_status": row.approval_status,
        "task_token": row.task_token,
        "result": row.result,
        "phase": row.phase,
    }


def _a2a(row: A2ARequest) -> dict:
    return {
        "id": row.id,
        "requester": row.requester,
        "topic": row.topic,
        "t_start": row.t_start,
        "t_end": row.t_end,
        "reason": row.reason,
        "decision": row.decision,
        "decision_reason": row.decision_reason,
        "status": row.status,
        "task_token": row.task_token,
        "presigned_url": row.presigned_url,
        "expires_in": row.expires_in,
        "resulting_revision": row.resulting_revision,
        "actor": row.actor,
        "detail": row.detail,
    }


def _handoff(row: Handoff) -> dict:
    return {
        "id": row.id,
        "revision": row.revision,
        "from_owner": row.from_owner,
        "to_owner": row.to_owner,
        "acceptance_status": row.acceptance_status,
        "document": row.document,
        "notification": row.notification,
    }


def _audit(row: AuditEvent) -> dict:
    return {
        "id": row.id,
        "actor": row.actor,
        "action": row.action,
        "asl_state": row.asl_state,
        "detail": row.detail,
        "at": row.created_at.isoformat(),
    }
