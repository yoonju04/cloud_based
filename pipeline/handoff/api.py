"""Ingest and read API. Stands in for API Gateway in front of FastAPI."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from handoff.convert import capsule_from_sil_run
from handoff.evidence import csv_to_ticks
from handoff.models import Capsule, Manifest, PairedResult
from handoff.resources import Services, Settings, build_services, object_key
from handoff.report import markdown
from handoff.chat import answer as case_chat
from handoff.workflow import (MissingCapsule, NotWaiting, RejectedCapsule, add_carla_rerun, add_result, code, code_bundle, decide, get_capsule,
                              list_audit, list_capsules, list_events, local_package, replay, rerun, run_capsule, run_sweep, delete_sweep, sweep_parameters, sweeps_view, report_prefill, send_dispatch, send_version, start_draft, submit,
                              update_dispatch, upload_code, videos)
from handoff import a2a as agents
from handoff import videos as video_index


class IngestBody(BaseModel):
    manifest: Manifest
    result: PairedResult
    local_csv: str
    sil_csv: str


# Where the SIMPHERA stand-in finds SIL runs. Each JSON file is one run, named by its file stem.
SIMPHERA_RUNS = Path(os.environ.get("HANDOFF_SIMPHERA_DIR") or Path(__file__).resolve().parents[2] / "sil-failure-platform" / "fidelity" / "records")


def simphera_runs() -> dict[str, Path]:
    if not SIMPHERA_RUNS.is_dir():
        return {}
    return {path.stem: path for path in sorted(SIMPHERA_RUNS.glob("*.json"))}


class VersionBody(BaseModel):
    by: str = Field(min_length=1, max_length=64)
    why: str = Field(max_length=500)
    files: dict[str, str]
    source: str | None = Field(default=None, max_length=200)


# The files a capsule is made of, as the object store keeps them (parquet only when pyarrow was there).
CAPSULE_FILES = {
    "manifest.json": "application/json",
    "result.json": "application/json",
    "telemetry/local.csv": "text/csv",
    "telemetry/sil.csv": "text/csv",
    "telemetry/local.parquet": "application/vnd.apache.parquet",
    "telemetry/sil.parquet": "application/vnd.apache.parquet",
}


class ChatMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=4000)


class ChatBody(BaseModel):
    role: str = Field(pattern="^(dev|test)$")
    messages: list[ChatMessage] = Field(default_factory=list, max_length=40)


class UploadBody(BaseModel):
    by: str = Field(min_length=1, max_length=64)
    filename: str = Field(min_length=1, max_length=200)
    content: str
    encoding: str = "text"  # a .zip comes as base64


class RunnerVideoBody(BaseModel):
    meta: dict
    run: dict | None = None
    mp4_base64: str
    source: str = "carla_runner"


class RerunBody(BaseModel):
    by: str = Field(min_length=1, max_length=64)


class DispatchBody(BaseModel):
    by: str = Field(default="테스트팀", max_length=64)
    notes: str | None = Field(default=None, max_length=2000)
    severity: str | None = None
    exclude_files: list[str] | None = None
    evidence: dict[str, bool] | None = None
    run: dict | None = None  # older clients: ignored
    triage: dict | None = None
    report: dict | None = None


class SendBody(BaseModel):
    by: str = Field(default="테스트팀", min_length=1, max_length=64)


class SweepBody(BaseModel):
    by: str = Field(default="테스트팀", min_length=1, max_length=64)
    parameter: str = Field(min_length=1, max_length=80)
    start: float
    end: float
    steps: int = 5


class CapsuleRunBody(BaseModel):
    by: str = Field(default="개발팀", min_length=1, max_length=64)
    target: str = "carla"


class DecisionBody(BaseModel):
    approved: bool
    by: str = Field(min_length=1, max_length=64)


def create_app(services: Services) -> FastAPI:
    app = FastAPI(title="Agentic Failure Handoff", version="0.1.0")
    app.state.services = services
    from handoff import carla_jobs, esmini_jobs

    app.include_router(carla_jobs.router(services, simphera_runs))  # CARLA job queue + runner endpoints + 코드 인계
    app.include_router(esmini_jobs.router(services))  # esmini on the developer's PC, started from the case page
    try:  # the bundled CARLA runner recordings become the initial data of an empty store
        video_index.seed_samples(services, services.settings.tenant)
    except Exception as exc:
        print(f"video seed skipped: {exc}", flush=True)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "llm": services.settings.llm_provider}

    # ---------------------------------------------------------------- Simulator Adapter Layer (read-only)

    @app.get("/v1/simulators")
    def simulators(x_tenant: str | None = Header(default=None)) -> dict:
        """The adapter registry: layers, each simulator's status and interface mapping, live status of the connected ones."""
        from handoff.simadapters import registry

        return registry.describe(services, x_tenant or services.settings.tenant)

    @app.get("/v1/simulators/{simulator_id}")
    def simulator(simulator_id: str, x_tenant: str | None = Header(default=None)) -> dict:
        from handoff.simadapters import registry

        try:
            return registry.get(simulator_id).card(services, x_tenant or services.settings.tenant)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="등록되지 않은 시뮬레이터예요") from exc

    @app.post("/v1/capsules")
    def ingest(body: IngestBody, x_tenant: str | None = Header(default=None)):
        tenant = x_tenant or body.manifest.tenant_id
        if body.manifest.tenant_id != tenant:
            raise HTTPException(status_code=403, detail="tenant does not match the capsule")
        try:
            capsule = Capsule(
                manifest=body.manifest,
                result=body.result,
                local_ticks=csv_to_ticks(body.local_csv),
                sil_ticks=csv_to_ticks(body.sil_csv),
            )
            accepted = submit(services, capsule)
        except RejectedCapsule as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        code = 202 if accepted["status"] == "queued" else 200
        return JSONResponse(accepted, status_code=code)

    @app.get("/v1/capsules")
    def index(x_tenant: str | None = Header(default=None)) -> dict:
        tenant = x_tenant or services.settings.tenant
        return {"capsules": list_capsules(services, tenant)}

    @app.get("/v1/capsules/{capsule_key}")
    def read(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        tenant = x_tenant or services.settings.tenant
        found = get_capsule(services, capsule_key, tenant)
        if found is None:
            raise HTTPException(status_code=404, detail="capsule not found")
        return found

    @app.get("/v1/capsules/{capsule_key}/audit")
    def audit(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        tenant = x_tenant or services.settings.tenant
        return {"capsule_key": capsule_key, "entries": list_audit(services, capsule_key, tenant)}

    @app.get("/v1/events")
    def events(after: int = 0, x_tenant: str | None = Header(default=None)) -> dict:
        """What the notification bell reads. NotifyCollaborators (Slack, Jira) would send the same rows."""
        return {"events": list_events(services, x_tenant or services.settings.tenant, after=after)}

    @app.get("/v1/integrations/simphera/runs")
    def simphera_index() -> dict:
        """SIL runs the SIMPHERA stand-in can hand over. A folder of run JSON, not SIMPHERA itself."""
        runs = []
        cases = {c["sources"].get("sil"): c for c in list_capsules(services, services.settings.tenant) if c.get("sources")}
        for run_id, path in simphera_runs().items():
            record = json.loads(path.read_text(encoding="utf-8"))
            case = cases.get(path.name)
            runs.append({"run_id": run_id, "file": path.name, "scenario": record.get("scenario"), "simulator": record.get("simulator"),
                         "verdict": record.get("verdict"), "seed": record.get("seed"), "contact_s": record.get("contact_s"),
                         "contact_speed_mps": record.get("contact_speed_mps"), "min_gap_m": record.get("min_gap_m"),
                         "brake_request_s": record.get("brake_request_s"), "case_key": case["capsule_key"] if case else None})
        return {"source": str(SIMPHERA_RUNS), "runs": runs}

    @app.post("/v1/integrations/simphera/runs/{run_id}")
    def simphera_pull(run_id: str, by: str = "테스트팀", x_tenant: str | None = Header(default=None)):
        """A SIL run that ended arrives alone. The developer's simulator makes its local run, then it is ingested."""
        path = simphera_runs().get(run_id)
        if path is None:
            raise HTTPException(status_code=404, detail="no such SIL run")
        try:
            capsule = capsule_from_sil_run(path, tenant_id=x_tenant or services.settings.tenant)
            accepted = submit(services, capsule)
        except (RejectedCapsule, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # new or already known (same key): the case stays with the test team as a draft capsule until 전송
        start_draft(services, accepted["capsule_key"], x_tenant or services.settings.tenant, by=by)
        return JSONResponse(accepted, status_code=202 if accepted["status"] == "queued" else 200)

    @app.get("/v1/capsules/{capsule_key}/handoff", response_class=PlainTextResponse)
    def handoff(capsule_key: str, x_tenant: str | None = Header(default=None)) -> str:
        return markdown(read(capsule_key, x_tenant))

    @app.post("/v1/capsules/{capsule_key}/sil-simulator/decision")
    def decision(capsule_key: str, body: DecisionBody, x_tenant: str | None = Header(default=None)) -> dict:
        return _step(lambda tenant: decide(services, capsule_key, tenant, approved=body.approved, by=body.by), x_tenant)

    @app.post("/v1/capsules/{capsule_key}/sil-simulator/result")
    def result(capsule_key: str, body: dict, x_tenant: str | None = Header(default=None)) -> dict:
        return _step(lambda tenant: add_result(services, capsule_key, tenant, body), x_tenant)

    @app.post("/v1/capsules/{capsule_key}/versions")
    def new_version(capsule_key: str, body: VersionBody, x_tenant: str | None = Header(default=None)) -> dict:
        """개발팀 수정: the edited files become the next version and go to the test team."""
        return _step(lambda tenant: send_version(services, capsule_key, tenant, by=body.by, why=body.why, files=body.files, origin=body.source), x_tenant)

    @app.post("/v1/capsules/{capsule_key}/reruns")
    def server_rerun(capsule_key: str, body: RerunBody, x_tenant: str | None = Header(default=None)) -> dict:
        """재실행: the current version on the same scenario and seed, local and SIL conditions, on the server."""
        return _step(lambda tenant: rerun(services, capsule_key, tenant, by=body.by), x_tenant)

    @app.post("/v1/capsules/{capsule_key}/reruns/carla")
    def carla_rerun(capsule_key: str, body: dict, by: str = "테스트팀", x_tenant: str | None = Header(default=None)) -> dict:
        """The CARLA rerun made on the test PC with handoff.rerun_local."""
        return _step(lambda tenant: add_carla_rerun(services, capsule_key, tenant, body, by=by), x_tenant)

    @app.patch("/v1/capsules/{capsule_key}/dispatch")
    def edit_dispatch(capsule_key: str, body: DispatchBody, x_tenant: str | None = Header(default=None)) -> dict:
        """캡슐 동봉: the test engineer edits the draft capsule (notes, severity, enclosed files and evidence, run settings)."""
        changes = {k: v for k, v in body.model_dump().items() if k != "by" and v is not None}
        return _step(lambda tenant: update_dispatch(services, capsule_key, tenant, by=body.by, changes=changes), x_tenant)

    @app.post("/v1/capsules/{capsule_key}/dispatch/send")
    def send_capsule(capsule_key: str, body: SendBody, x_tenant: str | None = Header(default=None)) -> dict:
        """전송: the capsule goes to the dev team's inbox."""
        return _step(lambda tenant: send_dispatch(services, capsule_key, tenant, by=body.by), x_tenant)

    @app.get("/v1/capsules/{capsule_key}/report-prefill")
    def capsule_report_prefill(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        """What the defect report can be filled with from the case's real data (marked auto-filled; empty where there is no data)."""
        return _step(lambda tenant: report_prefill(services, capsule_key, tenant), x_tenant)

    @app.get("/v1/capsules/{capsule_key}/sweeps")
    def capsule_sweeps(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        """경계 탐색 attached to the capsule, each point with its real CARLA job result so far."""
        return _step(lambda tenant: sweeps_view(services, capsule_key, tenant), x_tenant)

    @app.get("/v1/capsules/{capsule_key}/sweeps/parameters")
    def capsule_sweep_parameters(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        return _step(lambda tenant: sweep_parameters(services, capsule_key, tenant), x_tenant)

    @app.post("/v1/capsules/{capsule_key}/sweeps")
    def start_sweep(capsule_key: str, body: SweepBody, x_tenant: str | None = Header(default=None)) -> dict:
        """The test engineer's boundary search: one CARLA job per value between start and end (draft capsule only)."""
        return _step(lambda tenant: run_sweep(services, capsule_key, tenant, by=body.by, parameter=body.parameter, start=body.start, end=body.end, steps=body.steps), x_tenant)

    @app.delete("/v1/capsules/{capsule_key}/sweeps/{sweep_id}")
    def remove_sweep(capsule_key: str, sweep_id: str, by: str = "테스트팀", x_tenant: str | None = Header(default=None)) -> dict:
        return _step(lambda tenant: delete_sweep(services, capsule_key, tenant, by=by, sweep_id=sweep_id), x_tenant)

    @app.post("/v1/capsules/{capsule_key}/run")
    def capsule_run(capsule_key: str, body: CapsuleRunBody, x_tenant: str | None = Header(default=None)) -> dict:
        """The dev engineer runs the received capsule: CARLA (runner queue), local (server Python world), or both."""
        return _step(lambda tenant: run_capsule(services, capsule_key, tenant, by=body.by, target=body.target), x_tenant)

    @app.get("/v1/capsules/{capsule_key}/replay")
    def replay_runs(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        return _step(lambda tenant: replay(services, capsule_key, tenant), x_tenant)

    @app.get("/v1/capsules/{capsule_key}/code")
    def code_files(capsule_key: str, version: str | None = None, x_tenant: str | None = Header(default=None)) -> dict:
        return _step(lambda tenant: code(services, capsule_key, tenant, version), x_tenant)

    @app.get("/v1/capsules/{capsule_key}/bundle")
    def bundle(capsule_key: str, version: str | None = None, x_tenant: str | None = Header(default=None)) -> dict:
        """The code of a version for handoff.rerun_local on the test PC."""
        return _step(lambda tenant: code_bundle(services, capsule_key, tenant, version), x_tenant)

    @app.post("/v1/capsules/{capsule_key}/uploads")
    def upload(capsule_key: str, body: UploadBody, x_tenant: str | None = Header(default=None)) -> dict:
        """개발팀 수정: a .py or .ipynb, mapped onto the package, run and explained against that code; or a zip that carries its own scenario (next version, CARLA)."""
        return _step(lambda tenant: upload_code(services, capsule_key, tenant, filename=body.filename, content=body.content, by=body.by), x_tenant)

    @app.get("/v1/capsules/{capsule_key}/local-package")
    def local_zip(capsule_key: str, version: str | None = None, variant: str | None = None, x_tenant: str | None = Header(default=None)):
        """로컬 실행 패키지 (esmini): scenario, this version's code (variant: as_is | suggestion | upload:<id>), run scripts, README."""
        from handoff.localpkg import PackageError

        try:
            name, blob = local_package(services, capsule_key, x_tenant or services.settings.tenant, version=version, variant=variant)
        except PackageError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except MissingCapsule as exc:
            raise HTTPException(status_code=404, detail="capsule not found") from exc
        except NotWaiting as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Response(blob, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    # ---------------------------------------------------------------- A2A (handoff/a2a.py)

    @app.get("/v1/a2a/agents")
    def a2a_agents(request: Request) -> dict:
        base = str(request.base_url)
        return {"agents": [agents.agent_card(a, base) | {"card_url": f"/v1/a2a/{a}/.well-known/agent.json"} for a in agents.AGENTS]}

    @app.get("/v1/a2a/{agent}/.well-known/agent.json")
    def a2a_card(agent: str, request: Request) -> dict:
        if agent not in agents.AGENTS:
            raise HTTPException(status_code=404, detail="no such agent")
        return agents.agent_card(agent, str(request.base_url))

    @app.post("/v1/a2a/{agent}")
    async def a2a_rpc(agent: str, request: Request, x_tenant: str | None = Header(default=None)) -> JSONResponse:
        """JSON-RPC 2.0: tasks/send (skill in a data part) and tasks/get. Errors come back as JSON-RPC errors."""
        if agent not in agents.AGENTS:
            raise HTTPException(status_code=404, detail="no such agent")
        try:
            body = json.loads(await request.body() or b"null")
        except ValueError:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": agents.JSONRPC_PARSE, "message": "parse error"}})
        from starlette.concurrency import run_in_threadpool

        return JSONResponse(await run_in_threadpool(agents.handle, services, x_tenant or services.settings.tenant, agent, body))

    @app.get("/v1/capsules/{capsule_key}/a2a/tasks")
    def a2a_tasks(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        return {"capsule_key": capsule_key, "agents": {a: {"name": agents.AGENTS[a]["name"], "card_url": f"/v1/a2a/{a}/.well-known/agent.json"} for a in agents.AGENTS},
                "tasks": agents.list_tasks(services, x_tenant or services.settings.tenant, capsule_key)}

    @app.get("/v1/a2a/tasks/{task_id}/artifacts/{name}")
    def a2a_artifact(task_id: str, name: str, x_tenant: str | None = Header(default=None)):
        found = agents.artifact(services, x_tenant or services.settings.tenant, task_id, name)
        if found is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        data, media = found
        return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{task_id}_{name}"'})

    def _capsule_row(capsule_key: str, x_tenant: str | None) -> dict:
        found = get_capsule(services, capsule_key, x_tenant or services.settings.tenant)
        if found is None:
            raise HTTPException(status_code=404, detail="capsule not found")
        return found

    @app.get("/v1/capsules/{capsule_key}/capsule")
    def capsule_contents(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        """The capsule as it was handed over: its manifest and the files it is made of."""
        found = _capsule_row(capsule_key, x_tenant)
        tenant = found["tenant_id"]
        files = []
        for name, content_type in CAPSULE_FILES.items():
            key = object_key(tenant, capsule_key, name)
            if services.objects.exists(key):
                files.append({"name": name, "content_type": content_type, "size": len(services.objects.get_bytes(key))})
        manifest = json.loads(services.objects.get_bytes(object_key(tenant, capsule_key, "manifest.json")))
        return {"capsule_key": capsule_key, "manifest": manifest, "files": files}

    @app.get("/v1/capsules/{capsule_key}/capsule/{name:path}")
    def capsule_file(capsule_key: str, name: str, x_tenant: str | None = Header(default=None)) -> Response:
        if name not in CAPSULE_FILES:
            raise HTTPException(status_code=404, detail="not a capsule file")
        found = _capsule_row(capsule_key, x_tenant)
        key = object_key(found["tenant_id"], capsule_key, name)
        if not services.objects.exists(key):
            raise HTTPException(status_code=404, detail="file not stored")
        filename = capsule_key + "_" + name.replace("/", "_")
        return Response(services.objects.get_bytes(key), media_type=CAPSULE_FILES[name],
                        headers={"Content-Disposition": f"attachment; filename=\"{filename}\""})

    @app.post("/v1/capsules/{capsule_key}/chat")
    def chat(capsule_key: str, body: ChatBody, x_tenant: str | None = Header(default=None)) -> dict:
        """The case agent: a question about this case, answered from its record (a real model when one is set)."""
        tenant = x_tenant or services.settings.tenant
        found = get_capsule(services, capsule_key, tenant)
        if found is None:
            raise HTTPException(status_code=404, detail="capsule not found")
        return case_chat(services, found, [m.model_dump() for m in body.messages], body.role)

    @app.get("/v1/capsules/{capsule_key}/videos")
    def case_videos(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        """Recorded CARLA / esmini videos that ran exactly each version's code."""
        return _step(lambda tenant: videos(services, capsule_key, tenant), x_tenant)

    @app.post("/v1/videos")
    def runner_video(body: RunnerVideoBody, x_tenant: str | None = Header(default=None)) -> dict:
        """A simulator runner (CARLA on the test PC today, a GPU EC2 runner later) uploads what it filmed."""
        import base64

        tenant = x_tenant or services.settings.tenant
        try:
            return video_index.save(services, tenant, mp4=base64.b64decode(body.mp4_base64), meta=body.meta, run=body.run, source=body.source)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/v1/videos/{video_id}")
    def video_file(video_id: str, request: Request, x_tenant: str | None = Header(default=None)):
        """S3: redirect to a presigned URL (the browser streams from S3). Other stores: stream with Range support."""
        entry = video_index.get(services, x_tenant or services.settings.tenant, video_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="video not found")
        store = video_index.store_of(services)
        if hasattr(store, "presigned_url"):
            return RedirectResponse(store.presigned_url(entry["object_key"]), status_code=307)
        data = store.get_bytes(entry["object_key"])
        size, wanted = len(data), request.headers.get("range")
        found = re.match(r"bytes=(\d*)-(\d*)", wanted or "")
        if not found:
            return Response(data, media_type="video/mp4", headers={"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"})
        start = int(found.group(1)) if found.group(1) else max(0, size - int(found.group(2) or 0))
        end = min(size - 1, int(found.group(2))) if found.group(1) and found.group(2) else size - 1
        if start >= size:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        return Response(data[start:end + 1], status_code=206, media_type="video/mp4",
                        headers={"Content-Range": f"bytes {start}-{end}/{size}", "Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"})

    def _step(action, x_tenant: str | None) -> dict:
        try:
            return action(x_tenant or services.settings.tenant)
        except MissingCapsule as exc:
            raise HTTPException(status_code=404, detail="capsule not found") from exc
        except NotWaiting as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return app


def main() -> None:
    import uvicorn

    services = build_services(Settings.from_env())
    uvicorn.run(create_app(services), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))


if __name__ == "__main__":
    main()
