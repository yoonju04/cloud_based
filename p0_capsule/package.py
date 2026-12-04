"""Build the Investigation Capsule document from an aligned log."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from p0_capsule.align import align_messages
from p0_capsule.graph import TOPIC_SPECS, Backtrace, TopicSpec, backtrace
from sim_stack.aeb import TTC_LIMIT_S


@dataclass
class EvidencePackage:
    document: dict
    aligned_messages: list[dict]


def canonical_hash(payload) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def recording_catalog(duration_s: float) -> list[dict]:
    rows = []
    for spec in TOPIC_SPECS:
        if spec.classification == "reference":
            classification = "standard"
        else:
            classification = spec.classification
        if not spec.selectable and spec.classification != "confidential":
            continue
        rows.append(
            {
                "topic": spec.topic,
                "classification": classification,
                "t_start": 0.0,
                "t_end": duration_s,
            }
        )
    return rows


def build_package(
    raw_messages: list[dict],
    *,
    manifest: dict,
    capsule_id: str,
    tenant_id: str,
    project_id: str,
    owner: str,
    revision: int,
    t_start: float | None = None,
    t_end: float | None = None,
    duration_s: float,
    frozen_hypothesis: dict | None = None,
    provenance_extra: dict | None = None,
) -> EvidencePackage:
    aligned = align_messages(raw_messages)
    traced: Backtrace = backtrace(aligned, t_start=t_start, t_end=t_end)
    hypothesis = frozen_hypothesis or traced.initial_hypothesis
    signals = sorted(traced.signals, key=lambda item: (item["topic"], float(item["t"])))
    signals = json.loads(json.dumps(signals, ensure_ascii=False))
    evidence = _evidence_rows(signals, traced.selected_topics)
    min_ttc = traced.graph and _min_ttc(signals)
    observed = f"t={traced.failure_time_s:.1f}초 충돌, 최소 TTC {min_ttc:.1f}초 (기준 {TTC_LIMIT_S:.1f}초)"
    provenance = {
        "agent": "log_management_agent",
        "phase": "P0",
        "aligned_clock": "sim",
        "extractor": "dependency-backtrace",
        "note": "원본 로그는 보존한다. 캡슐은 역추적으로 고른 구간만 담는다.",
    }
    if provenance_extra:
        provenance.update(provenance_extra)
    document = {
        "capsule_id": capsule_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "revision": revision,
        "status": "sealed",
        "owner": owner,
        "baseline_run_id": manifest["baseline_run_id"],
        "root_cause": None,
        "selection_tags": ["failure"],
        "failure_context": {
            "scenario_id": manifest["scenario_id"],
            "requirement_id": manifest["requirement_id"],
            "failure_time_s": traced.failure_time_s,
            "expected_behavior": manifest["expected_behavior"],
            "observed_behavior": observed,
            "min_ttc_s": min_ttc,
            "ttc_limit_s": TTC_LIMIT_S,
        },
        "window": {
            "t_start": traced.t_start,
            "t_end": traced.t_end,
            "pre_s": 5.0,
            "post_s": 2.0,
        },
        "manifest": {
            **manifest,
            "recorded_catalog": recording_catalog(duration_s),
        },
        "graph": traced.graph,
        "initial_hypothesis": hypothesis,
        "signals": signals,
        "signals_sha256": canonical_hash(signals),
        "evidence": evidence,
        "provenance": provenance,
        "artifact_uris": {},
    }
    return EvidencePackage(document=document, aligned_messages=aligned)


def _evidence_rows(signals: list[dict], selected: list[str]) -> list[dict]:
    grouped: dict[str, list[dict]] = {topic: [] for topic in selected}
    for message in signals:
        grouped.setdefault(message["topic"], []).append(message)
    rows = []
    for topic, samples in grouped.items():
        if not samples:
            continue
        times = [float(sample["t"]) for sample in samples]
        rows.append(
            {
                "topic": topic,
                "module": samples[0].get("module"),
                "unit": samples[0].get("unit"),
                "clock_domain": "sim",
                "t_start": min(times),
                "t_end": max(times),
                "sample_count": len(samples),
                "sha256": canonical_hash(samples),
                "reason": "upstream of requirement.collision"
                if samples[0].get("module") != "ground_truth"
                else "simulator ground truth for comparison",
            }
        )
    return rows


def _min_ttc(signals: list[dict]) -> float:
    values = [
        float(message["value"])
        for message in signals
        if message["topic"] == "requirement.ttc_s" and isinstance(message["value"], (int, float))
    ]
    return min(values) if values else 0.0


def spec_for(topic: str) -> TopicSpec | None:
    for spec in TOPIC_SPECS:
        if spec.topic == topic:
            return spec
    return None
