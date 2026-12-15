"""esmini adapter (현재 PoC · 연결됨): wraps the esmini paths the server already has.

Scenario   fidelity.openscenario.render -> .xosc + OpenDRIVE road (handoff.localpkg.scenario_files,
           the same files EsminiWorld loads and the local package ships)
Execution  fidelity.run.run(backend="esmini") through handoff.sandbox.run_jobs (synchronous);
           recording: handoff.render -> handoff.record_esmini (esmini's own viewer, Xvfb)
Telemetry  fidelity ticks (EsminiWorld reads SE_GetObjectState each step) -> canonical
Result     handoff.kpi_eval (the same KPI the local package prints)
"""

from __future__ import annotations

import os
from pathlib import Path

from handoff.simadapters.base import Capabilities, ScenarioAdapter, SimulatorAdapter
from handoff.simadapters.canonical import CanonicalScenario
from handoff.simadapters.fidelity_common import FidelityResult, FidelityTelemetry, SandboxExecution

VERSION = "1.0.0"
ESMINI_RELEASE = "v3.12.1"


class EsminiScenario(ScenarioAdapter):
    formats = ("OpenSCENARIO 1.x (.xosc)", "OpenDRIVE (.xodr)")

    def prepare(self, scenario: CanonicalScenario) -> dict:
        from handoff.localpkg import scenario_files

        files = scenario_files(scenario.key, scenario.parameter_value)
        return {"format": "OpenSCENARIO + OpenDRIVE", "loader": "fidelity.world.EsminiWorld (SE_Init)",
                "files": {name: data.decode("utf-8") for name, data in files.items()}, "level": scenario.level, "seed": scenario.seed}


class EsminiExecution(SandboxExecution):
    def __init__(self) -> None:
        super().__init__("esmini", "esmini")

    @staticmethod
    def record(services, tenant: str, capsule_key: str, scenario: CanonicalScenario, version: str, **kw) -> bool:
        """The automatic esmini video of a version (handoff.render.schedule, unchanged)."""
        from handoff import render

        return render.schedule(services, tenant, capsule_key, scenario=scenario.key, value=scenario.parameter_value, seed=scenario.seed,
                               version=version, overrides=scenario.overrides, **kw)


def live(services, tenant: str) -> dict:
    from handoff import render

    lib = os.environ.get("ESMINI_LIB_PATH", "")
    has_lib = bool(lib) and Path(lib).is_file()
    can_film, why = render.available()
    if not has_lib:
        return {"ok": False, "label": "이 서버에는 esmini 라이브러리가 없어요 (ESMINI_LIB_PATH)", "library": False, "recording": False, "recording_note": why}
    return {"ok": True, "label": f"esmini {ESMINI_RELEASE} 라이브러리 연결됨" + (" · 자동 녹화 가능" if can_film else ""),
            "library": True, "recording": can_film, "recording_note": why}


def adapter() -> SimulatorAdapter:
    return SimulatorAdapter(
        id="esmini", name="esmini", version=VERSION, status="poc_connected",
        role="개발팀 로컬 시뮬레이터 · 서버 자동 녹화 (현재 PoC)",
        interface="libesminiLib (C API, ctypes) · 서버 child process · 로컬 패키지",
        scenario=EsminiScenario(), execution=EsminiExecution(), telemetry=FidelityTelemetry("esmini", VERSION), result=FidelityResult("esmini", VERSION),
        capabilities=Capabilities(scenario_formats=list(EsminiScenario.formats), execution=["sync"], can_stop=False,
                                  telemetry="40 Hz fidelity ticks (SE_GetObjectState)", video="esmini OSG 뷰어 녹화 (Xvfb, GPU 없음)",
                                  sensors="가림 판정은 fidelity 모델 (센서 시뮬레이션 없음)"),
        matches=("esmini",),
        mapping=[
            {"adapter": "Scenario", "does": "OpenSCENARIO(.xosc) + OpenDRIVE 생성", "code": "fidelity.openscenario.render · handoff.localpkg.scenario_files"},
            {"adapter": "Execution", "does": "동기 실행 (몇 초)", "code": "handoff.sandbox.run_jobs → fidelity.run.run(backend='esmini')"},
            {"adapter": "Telemetry", "does": "SE_GetObjectState → 40 Hz tick", "code": "fidelity.world.EsminiWorld · handoff.convert._tick"},
            {"adapter": "Result", "does": "판정·최소 간격·TTC", "code": "handoff.kpi_eval.evaluate"},
        ],
        references=[{"title": "esmini (GitHub)", "url": "https://github.com/esmini/esmini"}],
        notes=["esmini 결과는 Python 월드 재실행과 조금 다를 수 있어요 (다른 월드). 그 차이는 실험이 그대로 보여줘요."],
        live=live,
    )
