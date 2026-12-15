"""Turn fidelity run JSON, progress.jsonl, and sweep files into capsules.

This reads the files `fidelity.cli` writes. It does not import or change the
fidelity package. Pairing is by scenario, sweep parameter, backend, and seed.
A sweep stores the local run at seed 0 and pairs it with each SIL seed when
the seeds differ.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

from handoff.evidence import ticks_to_csv, ticks_to_parquet
from handoff.models import (
    SCHEMA_VERSION,
    Capsule,
    CapsuleFile,
    CodeVersions,
    Manifest,
    PairedResult,
    RealismSettings,
    ScenarioInfo,
    SensorSettings,
    SideResult,
    Tick,
    Vehicle,
)

CONVERTER = "handoff.convert 0.1"
# Length and width are the constants in fidelity/scenarios.py. The run JSON does not repeat them.
CAR_LENGTH_M = 4.5
CAR_WIDTH_M = 1.8
BACKENDS = {"python", "esmini", "carla"}
LEVELS = {"local", "sil"}

# Catalogue copied from fidelity/scenarios.py so this package stays independent.
SCENARIOS: dict[str, dict[str, Any]] = {
    "cut_in": {
        "parameter": "gap_m",
        "default": 14.0,
        "event_s": 2.0,
        "title": "끼어든 차가 급제동",
        "title_en": "cut-in then hard brake",
    },
    "hidden_stopped_car": {
        "parameter": "reveal_ttc_s",
        "default": 1.0,
        "event_s": 2.0,
        "title": "앞차에 가려진 정지 차량",
        "title_en": "stopped car hidden behind the lead",
    },
}


def convert_tree(root: Path, out: Path, *, revision: str | None = None, tenant_id: str = "demo") -> list[Path]:
    revision = revision or source_revision(root)
    groups: dict[tuple, dict[str, list]] = {}
    for path, meta in _discover(root):
        data = json.loads(path.read_text(encoding="utf-8"))
        ticks = _load_ticks(path, data)
        scenario = meta["scenario"]
        spec = SCENARIOS.get(scenario, {})
        parameter = spec.get("parameter", "sweep_value")
        value = meta["parameter_value"]
        if value is None:
            if "default" not in spec:
                raise ValueError(f"{path.name}: unknown scenario {scenario} and no sweep value in the filename")
            value = spec["default"]
        item = {"path": path, "data": data, "ticks": ticks, "parameter": parameter, "parameter_value": float(value), "scenario": scenario, "backend": meta["backend"]}
        key = (scenario, meta["backend"], round(float(value), 4))
        groups.setdefault(key, {"local": [], "sil": []})[meta["level"]].append(item)

    written: list[Path] = []
    for sides in groups.values():
        for sil in sides["sil"]:
            local = _match_local(sides["local"], sil["data"]["seed"])
            if local is None:
                continue
            capsule = _build(local, sil, revision=revision, tenant_id=tenant_id)
            folder = out / _folder_name(capsule)
            _write_folder(folder, capsule)
            written.append(folder)
    return written


def capsule_from_sil_run(path: Path, *, tenant_id: str = "demo", local_run: dict | None = None) -> Capsule:
    """A SIL run that came without its local run. The developer's own simulator makes that one
    (or the caller passes it: a scenario that came with its own code and scene, e.g. a handed-over zip)."""
    from handoff.reproduction import own_local_run, simulator_kind

    record = json.loads(path.read_text(encoding="utf-8"))
    record["ticks"] = _load_ticks(path, record)
    if not record["ticks"]:
        raise ValueError(f"{path.name} has no ticks")
    if local_run is not None:
        local, value = local_run, record.get("value")
    else:
        local, value = own_local_run(record)
    common = {"scenario": record["scenario"], "parameter": SCENARIOS.get(record["scenario"], {}).get("parameter", "sweep_value"), "parameter_value": value,
              "backend": simulator_kind(record["simulator"])}
    return _build({"path": Path("own_local_run"), "data": local, "ticks": local["ticks"], **common},
                  {"path": path, "data": record, "ticks": record["ticks"], **common}, revision=source_revision(), tenant_id=tenant_id)


def load_capsule_dir(path: Path) -> Capsule:
    manifest = Manifest.model_validate(json.loads((path / "manifest.json").read_text(encoding="utf-8")))
    result = PairedResult.model_validate(json.loads((path / "result.json").read_text(encoding="utf-8")))
    local_ticks = _csv_ticks(path / "telemetry" / "local.csv")
    sil_ticks = _csv_ticks(path / "telemetry" / "sil.csv")
    return Capsule(manifest=manifest, result=result, local_ticks=local_ticks, sil_ticks=sil_ticks)


def capsule_identity(manifest: Manifest, result: PairedResult) -> str:
    """Idempotency key for Step Functions.

    Same scenario, parameter, seeds, backend, realism, and outcome → one key.
    The git revision is not part of the key, so a resubmission of the same
    failure is a duplicate even if the converter stamp changed.
    """
    body = {
        "scenario": manifest.scenario.key,
        "parameter": manifest.scenario.parameter,
        "parameter_value": _q(manifest.scenario.parameter_value),
        "seed": manifest.seed,
        "local_seed": manifest.local_seed,
        "backend": manifest.backend,
        "realism": {
            "local": _realism_blob(manifest.realism["local"]),
            "sil": _realism_blob(manifest.realism["sil"]),
        },
        "local_verdict": result.local.verdict,
        "sil_verdict": result.sil.verdict,
        "local_contact_s": _q(result.local.contact_s),
        "sil_contact_s": _q(result.sil.contact_s),
        "local_min_gap_m": _q(result.local.min_gap_m),
        "sil_min_gap_m": _q(result.sil.min_gap_m),
    }
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
    return "cap_" + digest


def source_revision(start: Path | None = None) -> str:
    env = os.environ.get("HANDOFF_SOURCE_REVISION")
    if env:
        return env
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=start or Path.cwd(),
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _discover(root: Path):
    for path in sorted(root.glob("*.json")):
        meta = _parse_run_name(path.name)
        if meta:
            yield path, meta
    for folder in sorted(p for p in root.glob("sweep_*") if p.is_dir()):
        scenario, backend = _parse_sweep_dir(folder.name)
        for path in sorted(folder.glob("*.json")):
            meta = _parse_sweep_file(path.name, scenario, backend)
            if meta:
                yield path, meta


def _parse_run_name(name: str) -> dict | None:
    stem = name[:-5] if name.endswith(".json") else ""
    if "_" not in stem:
        return None
    backend = stem.rsplit("_", 1)[-1]
    if backend not in BACKENDS:
        return None
    rest = stem[: -(len(backend) + 1)]
    level = rest.rsplit("_", 1)[-1]
    if level not in LEVELS:
        return None
    scenario = rest[: -(len(level) + 1)]
    return {"scenario": scenario, "level": level, "backend": backend, "parameter_value": None}


def _parse_sweep_dir(name: str) -> tuple[str, str]:
    body = name[len("sweep_") :]
    backend = body.rsplit("_", 1)[-1]
    if backend not in BACKENDS:
        raise ValueError(f"sweep folder {name} does not end with a known backend")
    return body[: -(len(backend) + 1)], backend


def _parse_sweep_file(name: str, scenario: str, backend: str) -> dict | None:
    stem = name[:-5] if name.endswith(".json") else ""
    seed_s = stem.rsplit("_", 1)[-1]
    rest = stem[: -(len(seed_s) + 1)]
    level = rest.rsplit("_", 1)[-1]
    if level not in LEVELS:
        return None
    value_s = rest[: -(len(level) + 1)]
    return {
        "scenario": scenario,
        "level": level,
        "backend": backend,
        "parameter_value": float(value_s),
        "seed_in_name": int(seed_s),
    }


def _load_ticks(path: Path, data: dict) -> list[dict]:
    ticks = data.get("ticks") or []
    if ticks:
        return ticks
    progress = path.with_suffix(".progress.jsonl")
    if not progress.is_file():
        return []
    rows = []
    for line in progress.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _match_local(locals_: list[dict], sil_seed: int) -> dict | None:
    same = [item for item in locals_ if item["data"]["seed"] == sil_seed]
    if same:
        return same[0]
    zeros = [item for item in locals_ if item["data"]["seed"] == 0]
    if zeros and sil_seed != 0:
        return zeros[0]
    if len(locals_) == 1:
        return locals_[0]
    return None


def _build(local: dict, sil: dict, *, revision: str, tenant_id: str) -> Capsule:
    spec = SCENARIOS.get(local["scenario"], {})
    local_ticks = [_tick(row) for row in local["ticks"]]
    sil_ticks = [_tick(row) for row in sil["ticks"]]
    realism = {
        "local": RealismSettings.model_validate(local["data"]["realism"]),
        "sil": RealismSettings.model_validate(sil["data"]["realism"]),
    }
    sensor = {
        mode: SensorSettings(
            line_of_sight=settings.line_of_sight,
            lidar_hz=settings.lidar_hz,
            position_noise_m=settings.position_noise_m,
        )
        for mode, settings in realism.items()
    }
    notes = sil["data"].get("notes") or {}
    speed = local_ticks[0].ego_speed if local_ticks else 0.0
    result = PairedResult(
        local=_side("local", local["data"]),
        sil=_side("sil", sil["data"]),
    )
    manifest = Manifest(
        schema_version=SCHEMA_VERSION,
        capsule_key="pending",
        idempotency_key="pending",
        tenant_id=tenant_id,
        scenario=ScenarioInfo(
            key=local["scenario"],
            title=spec.get("title", local["scenario"]),
            title_en=spec.get("title_en", local["scenario"]),
            parameter=local["parameter"],
            parameter_value=local["parameter_value"],
            event_s=spec.get("event_s"),
        ),
        seed=int(sil["data"]["seed"]),
        local_seed=int(local["data"]["seed"]),
        backend=local["backend"],
        simulator=str(sil["data"].get("simulator") or local["data"].get("simulator") or local["backend"]),
        vehicle=Vehicle(
            length_m=CAR_LENGTH_M,
            width_m=CAR_WIDTH_M,
            ego_speed_mps=round(speed, 4),
            mass_kg=notes.get("mass_kg"),
        ),
        sensor=sensor,
        realism=realism,
        code_versions=CodeVersions(
            stack="sil-failure-platform fidelity Stack (same binary for local and SIL)",
            fidelity_revision=revision,
            converter=CONVERTER,
        ),
        sources={"local": _rel(local["path"]), "sil": _rel(sil["path"])},
        adapters=_adapters(local["data"], sil["data"]),
    )
    key = capsule_identity(manifest, result)
    manifest.capsule_key = key
    manifest.idempotency_key = key
    return Capsule(manifest=manifest, result=result, local_ticks=local_ticks, sil_ticks=sil_ticks)


def _adapters(local: dict, sil: dict) -> dict:
    """Which simulator adapter produced each side (handoff.simadapters registry, by the run's simulator label)."""
    from handoff.simadapters.registry import manifest_stamps

    return manifest_stamps(local.get("simulator"), sil.get("simulator"))


def _side(mode: str, data: dict) -> SideResult:
    return SideResult(
        mode=mode,  # type: ignore[arg-type]
        verdict=data["verdict"],
        collision=data["verdict"] == "FAIL",
        contact_s=data.get("contact_s"),
        contact_speed_mps=data.get("contact_speed_mps"),
        min_gap_m=data.get("min_gap_m"),
        brake_request_s=data.get("brake_request_s"),
        phantom_brake=bool(data.get("phantom_brake")),
        first_seen_s={k: float(v) for k, v in (data.get("first_seen_s") or {}).items()},
        simulator=str(data.get("simulator") or ""),
        notes=data.get("notes") or {},
    )


def _tick(row: dict) -> Tick:
    cars = {
        name: {"gap": float(car["gap"]), "lateral": float(car["lateral"]), "speed": float(car["speed"])}
        for name, car in (row.get("cars") or {}).items()
    }
    return Tick(
        t=float(row["t"]),
        ego_speed=float(row["ego_speed"]),
        request=float(row["request"]),
        visible=list(row.get("visible") or []),
        sensor_frame=bool(row.get("sensor_frame")),
        cars=cars,
    )


def _write_folder(folder: Path, capsule: Capsule) -> None:
    telemetry = folder / "telemetry"
    telemetry.mkdir(parents=True, exist_ok=True)
    manifest = capsule.manifest.model_dump()
    result = capsule.result.model_dump()
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (folder / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (telemetry / "local.csv").write_text(ticks_to_csv(capsule.local_ticks), encoding="utf-8")
    (telemetry / "sil.csv").write_text(ticks_to_csv(capsule.sil_ticks), encoding="utf-8")
    try:
        (telemetry / "local.parquet").write_bytes(ticks_to_parquet(capsule.local_ticks))
        (telemetry / "sil.parquet").write_bytes(ticks_to_parquet(capsule.sil_ticks))
    except ImportError:
        pass
    # Keep a schema-shaped sibling so a reader can validate without loading traces.
    document = CapsuleFile(manifest=capsule.manifest, result=capsule.result)
    (folder / "capsule.json").write_text(document.model_dump_json(indent=2) + "\n", encoding="utf-8")


def _folder_name(capsule: Capsule) -> str:
    value = capsule.manifest.scenario.parameter_value
    rounded = round(float(value), 4)
    text = str(int(rounded)) if rounded == int(rounded) else str(rounded).replace(".", "p")
    return f"{capsule.manifest.scenario.key}_{capsule.manifest.scenario.parameter}_{text}_seed{capsule.manifest.seed}"


def _csv_ticks(path: Path) -> list[Tick]:
    from handoff.evidence import csv_to_ticks

    return csv_to_ticks(path.read_text(encoding="utf-8"))


def _rel(path: Path) -> str:
    if path.parent.name.startswith("sweep_"):
        return f"{path.parent.name}/{path.name}"
    return path.name


def _q(value: Any) -> float | None:
    if value is None:
        return None
    return round(float(value), 4)


def _realism_blob(settings: RealismSettings) -> dict:
    raw = settings.model_dump()
    raw.pop("name", None)
    for key, value in list(raw.items()):
        if isinstance(value, float):
            raw[key] = round(value, 4)
    return raw
