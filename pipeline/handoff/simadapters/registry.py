"""Registry of simulator adapters, and the provenance stamp every run and capsule carries."""

from __future__ import annotations

from handoff.models import AdapterStamp
from handoff.simadapters.base import SimulatorAdapter

_ADAPTERS: dict[str, SimulatorAdapter] = {}
ORDER = ("carla", "esmini", "veos", "simphera", "python")  # the diagram's order, then the internal world


def register(adapter: SimulatorAdapter) -> SimulatorAdapter:
    _ADAPTERS[adapter.id] = adapter
    return adapter


def _load() -> None:
    if _ADAPTERS:
        return
    from handoff.simadapters import carla, esmini, python_world, simphera, veos

    for module in (carla, esmini, veos, simphera, python_world):
        register(module.adapter())


def get(simulator_id: str) -> SimulatorAdapter:
    _load()
    try:
        return _ADAPTERS[simulator_id]
    except KeyError as exc:
        raise KeyError(f"등록되지 않은 시뮬레이터예요: {simulator_id}") from exc


def all_adapters() -> list[SimulatorAdapter]:
    _load()
    return sorted(_ADAPTERS.values(), key=lambda a: ORDER.index(a.id) if a.id in ORDER else len(ORDER))


def resolve(simulator_label: str | None) -> SimulatorAdapter | None:
    """The adapter that produced a run, from the run's simulator label (fidelity Result.simulator: 'esmini', 'carla (Carla/Maps/Town04_Opt)', 'python (no simulator)')."""
    label = str(simulator_label or "").strip().lower()
    if not label:
        return None
    for adapter in all_adapters():
        if any(label.startswith(prefix) for prefix in adapter.matches):
            return adapter
    return None


def stamp(simulator_label: str | None) -> dict | None:
    adapter = resolve(simulator_label)
    return adapter.stamp(str(simulator_label or "")).model_dump() if adapter else None


def provenance(manifest: dict, result: dict) -> dict:
    """Which adapter produced each side of a capsule. Recorded in the manifest since adapters exist; derived from the run's simulator label before that."""
    recorded = (manifest or {}).get("adapters") or {}
    out = {}
    for mode in ("local", "sil"):
        if recorded.get(mode):
            out[mode] = {**recorded[mode], "recorded": True}
            continue
        label = ((result or {}).get(mode) or {}).get("simulator")
        if not label and mode == "sil":
            label = (manifest or {}).get("simulator")
        found = stamp(label)
        out[mode] = {**found, "recorded": False} if found else None
    return out


def manifest_stamps(local_label: str | None, sil_label: str | None) -> dict[str, AdapterStamp]:
    out = {}
    for mode, label in (("local", local_label), ("sil", sil_label)):
        adapter = resolve(label)
        if adapter is not None:
            out[mode] = adapter.stamp(str(label))
    return out


LAYERS = [
    {"id": "simulators", "title": "시뮬레이터", "note": "CARLA·esmini는 현재 PoC, VEOS·SIMPHERA는 통합 후보"},
    {"id": "adapters", "title": "Simulator Adapter Layer", "note": "Scenario · Execution · Telemetry · Result 어댑터 4개",
     "items": [
         {"id": "scenario", "name": "Scenario Adapter", "does": "표준 시나리오(OpenSCENARIO + 파라미터 + seed + 조건) → 시뮬레이터 입력"},
         {"id": "execution", "name": "Execution Adapter", "does": "실행 시작·상태·중단 (동기 실행 또는 작업 큐)"},
         {"id": "telemetry", "name": "Telemetry Adapter", "does": "시뮬레이터 신호 → 표준 신호 이름·SI 단위 시계열"},
         {"id": "result", "name": "Result Adapter", "does": "시뮬레이터 결과 → 표준 판정·지표 (충돌 시각, 최소 간격, TTC)"},
     ]},
    {"id": "capsule", "title": "Canonical Investigation Capsule", "note": "표준화된 실패 데이터 구조 (manifest · result · telemetry, 어댑터 출처 기록)"},
    {"id": "platform", "title": "Failure Handoff Platform", "note": "시뮬레이터와 독립적인 분석 로직 (규칙 · 실험 · AI 분석 · A2A)"},
]


def describe(services=None, tenant: str = "demo") -> dict:
    from handoff.simadapters.canonical import CANONICAL_SCHEMA_VERSION, METRICS, SIGNALS

    cards = [a.card(services, tenant) for a in all_adapters()]
    return {
        "layers": LAYERS,
        "simulators": [c for c in cards if c["status"] != "internal"],
        "internal": [c for c in cards if c["status"] == "internal"],
        "canonical": {"schema_version": CANONICAL_SCHEMA_VERSION, "signals": [s.model_dump() for s in SIGNALS.values()], "metrics": METRICS},
        "doc": "docs/simulator-adapter-layer.md",
    }
