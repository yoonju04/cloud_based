"""Turn a run folder into time series and an Investigation Capsule document.

The folder is what `run_capture.py` writes. The checked-in sample is the
same shape, built from SIL_HACKATHON `result_10/R00-0006-drift` (real CARLA
frames and module logs). That sample has no recorder file: the historical
run did not call start_recorder.
"""

from __future__ import annotations

import json
from pathlib import Path

from carla_capture.catalog import CATALOG, default_lanes, spec_for
from p0_capsule.package import canonical_hash

SUPERVISOR_THRESHOLD_M = 0.6


def default_run_dir() -> Path:
    import os

    env = os.getenv("CARLA_RUN_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[1] / "fixtures" / "carla_r00_0006_drift"


def load_run(path: str | Path) -> dict:
    root = Path(path)
    manifest = _read_json(root / "manifest.json")
    environment = _read_json(root / "environment.json")
    world_map = _read_json(root / "map.json")
    actors = _read_json(root / "actors.json")
    ticks = [_json_line(line) for line in (root / "module_ticks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    camera = _read_json(root / "camera" / "frames.json")
    return {
        "root": root,
        "manifest": manifest,
        "environment": environment,
        "map": world_map,
        "actors": actors,
        "ticks": ticks,
        "camera": camera,
    }


def build_document(run: dict, *, capsule_id: str, tenant_id: str, project_id: str, owner: str, revision: int = 1,
                   extra_lanes: list[str] | None = None) -> dict:
    ticks = run["ticks"]
    failure_t, failure_kind = _failure(ticks)
    window = {"t_start": round(failure_t - 3.0, 2), "t_end": round(failure_t + 3.0, 2)}
    suspicious = _suspicious(ticks, failure_t)
    lanes = list(dict.fromkeys(default_lanes() + (extra_lanes or [])))
    series = {topic: _series(ticks, topic, window) for topic in lanes}
    diagnosis = _diagnose(ticks, failure_t, run["manifest"])
    summary = _summary(run["manifest"], failure_t, failure_kind, diagnosis)
    signals = [{"t": row["t"], "topic": topic, "value": row["v"]} for topic, rows in series.items() for row in rows]
    catalog_rows = [
        {
            "topic": item.topic,
            "label": item.label,
            "unit": item.unit,
            "template": item.template,
            "purpose": item.purpose,
            "classification": item.classification,
            "default_lane": item.default_lane,
        }
        for item in CATALOG
    ]
    duration = float(ticks[-1]["t"]) if ticks else 0.0
    recorded = []
    for item in CATALOG:
        if item.classification == "confidential" or _topic_present(ticks, item.topic) or item.topic == "supervisor_threshold_m":
            recorded.append({
                "topic": item.topic,
                "classification": item.classification,
                "t_start": 0.0,
                "t_end": duration,
            })
    marker_label = "충돌" if failure_kind == "collision" else "MPC→LQR"
    camera_frames = []
    for frame in run["camera"].get("frames", []):
        if window["t_start"] - 0.2 <= float(frame["t"]) <= window["t_end"] + 0.2:
            camera_frames.append({"t": frame["t"], "file": frame["file"]})
    return {
        "capsule_id": capsule_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "revision": revision,
        "status": "sealed",
        "owner": owner,
        "baseline_run_id": run["manifest"].get("run_id"),
        "root_cause": None,
        "selection_tags": ["failure"],
        "source": {
            "kind": "carla",
            "simulator": "CARLA 0.9.15",
            "sample": bool(run["manifest"].get("sample")),
            "label": run["manifest"].get("label"),
            "upstream": run["manifest"].get("upstream"),
        },
        "failure_context": {
            "scenario_id": run["manifest"].get("scenario_id"),
            "requirement_id": "lane-keeping",
            "failure_time_s": failure_t,
            "failure_kind": failure_kind,
            "expected_behavior": "경로 차선을 유지하고 MPC가 조향을 맡는다",
            "observed_behavior": summary["one_line"],
            "min_ttc_s": None,
            "ttc_limit_s": None,
        },
        "window": window,
        "suspicious_window": suspicious,
        "summary_card": {
            "failure_time_s": failure_t,
            "priority_module": "Planning",
            "priority_module_key": "planning",
            "reproduction": run["manifest"].get("reproduction", "기록 1회"),
            "revision_label": f"{revision:02d}",
        },
        "failure_summary": summary["paragraph"],
        "trace": {
            "lanes": [
                {"topic": topic, "label": spec_for(topic).label if spec_for(topic) else topic,
                 "unit": spec_for(topic).unit if spec_for(topic) else "", "samples": series[topic]}
                for topic in lanes
            ],
            "marker": {"t": failure_t, "label": marker_label},
        },
        "camera": {
            "clip": run["camera"].get("clip"),
            "frames": camera_frames,
            "note": "CARLA 전방 카메라. 프레임 시각은 시뮬 시계.",
        },
        "diagnosis": diagnosis,
        "initial_hypothesis": {
            "target_module": "planning",
            "statement": diagnosis["next_hypothesis"],
            "state": "proposed",
            "status_label": "검증 전",
        },
        "map": run["map"],
        "actors": run["actors"],
        "environment": run["environment"],
        "catalog": catalog_rows,
        "manifest": {
            **{k: v for k, v in run["manifest"].items() if k != "label"},
            "recorded_catalog": recorded,
            "expected_behavior": "경로 차선을 유지하고 MPC가 조향을 맡는다",
            "baseline_run_id": run["manifest"].get("run_id"),
        },
        "graph": {"nodes": [], "edges": []},
        "signals": signals,
        "signals_sha256": canonical_hash(signals),
        "evidence": [
            {"topic": topic, "module": "planning" if "steer" in topic or topic.startswith("tracking") else "vehicle",
             "t_start": window["t_start"], "t_end": window["t_end"], "sample_count": len(series[topic]),
             "reason": spec_for(topic).purpose if spec_for(topic) else ""}
            for topic in lanes
        ],
        "provenance": {
            "agent": "log_management_agent",
            "phase": "P0",
            "extractor": "carla-module-ticks",
            "note": "예외 없이 끝나도 차는 경로를 벗어난다. 캡슐은 그 틱의 조향·횡오차·인계만 고른다.",
        },
        "artifact_uris": {},
    }


def _failure(ticks: list[dict]) -> tuple[float, str]:
    for row in ticks:
        if row.get("collision"):
            return float(row["t"]), "collision"
    for row in ticks:
        if row.get("active_controller") not in (None, "mpc") and row.get("supervisor_reason"):
            return float(row["t"]), str(row["supervisor_reason"])
    return float(ticks[-1]["t"]) if ticks else 0.0, "unknown"


def _suspicious(ticks: list[dict], failure_t: float) -> dict:
    over = [float(row["t"]) for row in ticks if _num(row.get("tracking_error_m")) is not None and abs(_num(row["tracking_error_m"])) >= SUPERVISOR_THRESHOLD_M]
    if over:
        return {"t_start": round(min(over) - 0.5, 2), "t_end": round(max(failure_t, min(over)) + 0.35, 2)}
    return {"t_start": round(failure_t - 0.7, 2), "t_end": round(failure_t + 0.35, 2)}


def _series(ticks: list[dict], topic: str, window: dict) -> list[dict]:
    rows = []
    for row in ticks:
        if not window["t_start"] - 1e-6 <= float(row["t"]) <= window["t_end"] + 1e-6:
            continue
        if topic == "supervisor_threshold_m":
            value = SUPERVISOR_THRESHOLD_M
        else:
            value = row.get(topic)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)):
            rows.append({"t": round(float(row["t"]), 3), "v": round(float(value), 4)})
    return rows


def _topic_present(ticks: list[dict], topic: str) -> bool:
    if topic == "supervisor_threshold_m":
        return True
    return any(isinstance(row.get(topic), (int, float)) and not isinstance(row.get(topic), bool) for row in ticks)


def _diagnose(ticks: list[dict], failure_t: float, manifest: dict) -> dict:
    around = [row for row in ticks if abs(float(row["t"]) - failure_t) <= 1.0]
    lane = [_num(row.get("lane_offset_m")) for row in around]
    track = [_num(row.get("tracking_error_m")) for row in around]
    lane = [v for v in lane if v is not None]
    track = [v for v in track if v is not None]
    gap = max(abs(a - b) for a, b in zip(lane, track)) if lane and track else 0.0
    later = [row for row in ticks if float(row["t"]) >= failure_t + 2.0]
    recovered = bool(later) and max(abs(_num(row.get("lane_offset_m")) or 0.0) for row in later[-20:]) < 0.2
    modules = [
        {
            "module": "Perception",
            "key": "perception",
            "state": "rejected",
            "state_label": "기각",
            "finding": f"인계 전후 실제 횡오차와 MPC 횡오차의 차이는 최대 {gap:.2f} m. 인지 입력이 어긋난 증거는 없다.",
            "emphasis": False,
        },
        {
            "module": "Planning",
            "key": "planning",
            "state": "proposed",
            "state_label": "검증 전",
            "finding": (
                f"MPC 출력에 {manifest.get('fault_mode', 'drift')} 가 실렸다 "
                f"(시작 {manifest.get('fault_start_s')} s, 크기 {manifest.get('fault_magnitude')} rad/s). "
                f"t={failure_t:.2f}s에 횡오차가 기준 {SUPERVISOR_THRESHOLD_M:.1f} m를 넘겨 감독기가 LQR로 넘겼다. "
                "프로세스는 예외 없이 끝났다."
            ),
            "emphasis": True,
        },
        {
            "module": "Control",
            "key": "control",
            "state": "rejected" if recovered else "inconclusive",
            "state_label": "기각" if recovered else "미정",
            "finding": "인계 뒤 LQR 조향으로 횡오차가 다시 줄었다. 제어가 명령을 못 따른 흔적은 없다."
            if recovered else "인계 이후 구간이 짧아 제어 추종을 아직 닫지 못했다.",
            "emphasis": False,
        },
        {
            "module": "Environment",
            "key": "environment",
            "state": "inconclusive",
            "state_label": "미정",
            "finding": f"타이어 마찰 스케일 {manifest.get('tire_friction_scale', '기록 없음')}, 날씨 id {manifest.get('weather_id', '기록 없음')}. 원인으로 단정하지 않는다.",
            "emphasis": False,
        },
    ]
    return {
        "modules": modules,
        "next_hypothesis": "MPC 조향에 실린 drift를 빼면 같은 경로·같은 시드에서 횡오차가 0.6 m를 넘기 전에 인계가 나지 않는다.",
        "root_cause": None,
    }


def _summary(manifest: dict, failure_t: float, failure_kind: str, diagnosis: dict) -> dict:
    town = manifest.get("town", "CARLA")
    one = f"t={failure_t:.2f}s {failure_kind}. {town}에서 MPC drift 뒤 LQR로 인계. 예외는 없었다."
    paragraph = (
        f"{manifest.get('scenario_id', 'run')} / {town}. "
        f"MPC 조향에 drift({manifest.get('fault_magnitude')} rad/s)가 t={manifest.get('fault_start_s')}s부터 실렸고, "
        f"t={failure_t:.2f}s에 감독기가 tracking_divergence로 LQR에 넘겼다. "
        "로그 전체에는 경로 완료율과 속도 위반만 보이고, 인계 이유는 틱 로그를 열어야 나온다. "
        + diagnosis["modules"][1]["finding"]
    )
    return {"one_line": one, "paragraph": paragraph}


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _json_line(line: str) -> dict:
    return json.loads(line)


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None
