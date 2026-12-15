"""The internal Python world (내부 기준 월드): the server's fast reference world, not a product simulator.

Used for the server's predictions and experiments (handoff.reproduction, codeflow reruns) when the
case was recorded there or HANDOFF_SIM_BACKEND=python. Shown apart from the four simulators.
"""

from __future__ import annotations

from handoff.simadapters.base import Capabilities, ScenarioAdapter, SimulatorAdapter
from handoff.simadapters.canonical import CanonicalScenario
from handoff.simadapters.fidelity_common import FidelityResult, FidelityTelemetry, SandboxExecution

VERSION = "1.0.0"


class PythonScenario(ScenarioAdapter):
    formats = ("fidelity scenario (fidelity.scenarios.build)",)

    def prepare(self, scenario: CanonicalScenario) -> dict:
        return {"format": self.formats[0], "scenario": scenario.key, "parameter_value": scenario.parameter_value, "seed": scenario.seed, "level": scenario.level}


def adapter() -> SimulatorAdapter:
    return SimulatorAdapter(
        id="python", name="Python 월드", version=VERSION, status="internal",
        role="서버 안 기준 월드 · 예측과 원인 실험용 (제품 시뮬레이터 아님)", interface="in-process (handoff.sandbox)",
        scenario=PythonScenario(), execution=SandboxExecution("python", "python"), telemetry=FidelityTelemetry("python", VERSION),
        result=FidelityResult("python", VERSION),
        capabilities=Capabilities(scenario_formats=list(PythonScenario.formats), execution=["sync"], can_stop=False,
                                  telemetry="40 Hz fidelity ticks", video="없음"),
        matches=("python",),
        live=lambda services, tenant: {"ok": True, "label": "서버 안에서 항상 사용 가능"},
        module="handoff.simadapters.python_world",
    )
