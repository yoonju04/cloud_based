"""dSPACE VEOS adapter (통합 후보 · 미연결): mapped onto the ASAM XIL Testbench MAPort, not connected.

VEOS is reached through dSPACE's XIL API implementation (Platform API Package: a MAPort server for
VEOS model variables: read, write, capture, stimulus). ASM models run on VEOS; ASM AURELION adds
the camera/radar/lidar sensor simulation and 3D visualization next to it (not mapped here).

Interface mapping (docs/simulator-adapter-layer.md):
  ScenarioAdapter   MAPort.LoadConfiguration(path) + Configure(config, forceConfig); scenario
                    parameters written with MAPort.Write(variable, value) before StartSimulation
  ExecutionAdapter  MAPort.StartSimulation() / StopSimulation() / getState()
                    eSIMULATION_RUNNING -> running, eSIMULATION_STOPPED -> done, eDISCONNECTED -> not connected
  TelemetryAdapter  MAPort.CreateCapture(taskName) -> Capture.setVariables([...]) -> Start(writer)
                    -> Fetch(whenFinished=True) / getCaptureResult(); units converted with canonical.UNITS
  ResultAdapter     canonical KPI computed by handoff.kpi_eval from the captured canonical ticks

Every call raises NotConnected: there is no VEOS installation, licence, XIL server or model here, and
the model variable paths below are placeholders to be replaced by the real ASM model's names.
"""

from __future__ import annotations

from handoff.simadapters.base import (Capabilities, ExecutionAdapter, NotConnected, ResultAdapter, RunContext, RunHandle, ScenarioAdapter,
                                      SimulatorAdapter, TelemetryAdapter)
from handoff.simadapters.canonical import CanonicalResult, CanonicalScenario, CanonicalTelemetry

VERSION = "0.1.0-draft"
WHY = "VEOS 설치·라이선스·XIL MAPort 서버·ASM 모델이 이 플랫폼에 없어요"

# ASAM XIL MAPortState -> canonical run state (None: no run to report)
MAPORT_STATE = {"eSIMULATION_RUNNING": "running", "eSIMULATION_STOPPED": "done", "eDISCONNECTED": None}

# Placeholder model variable paths (to be replaced with the ASM model's real names) -> canonical signal, unit at the source
SIGNAL_MAP_DRAFT = {
    "<ASM 모델>/Ego/v_x [km/h]": "ego.speed",
    "<ASM 모델>/ADAS/a_x_request [m/s^2]": "ego.accel_request",
    "<ASM 모델>/Fellow[i]/distance [m]": "target.gap",
    "<ASM 모델>/Fellow[i]/lateral_offset [m]": "target.lateral",
    "<ASM 모델>/Fellow[i]/v_x [km/h]": "target.speed",
}


class VeosScenario(ScenarioAdapter):
    formats = ("XIL MAPort 설정 (LoadConfiguration/Configure)", "ASM 시나리오 파라미터 (MAPort.Write)")

    def prepare(self, scenario: CanonicalScenario) -> dict:
        raise NotConnected("veos", "MAPort.LoadConfiguration / Write", WHY)


class VeosExecution(ExecutionAdapter):
    modes = ("sync",)

    def start(self, scenario: CanonicalScenario, ctx: RunContext) -> RunHandle:
        raise NotConnected("veos", "MAPort.StartSimulation", WHY)

    def status(self, run_id: str, ctx: RunContext) -> RunHandle:
        raise NotConnected("veos", "MAPort.getState", WHY)

    def stop(self, run_id: str, ctx: RunContext) -> RunHandle:
        raise NotConnected("veos", "MAPort.StopSimulation", WHY)


class VeosTelemetry(TelemetryAdapter):
    signal_map = SIGNAL_MAP_DRAFT

    def to_canonical(self, run: dict) -> CanonicalTelemetry:
        raise NotConnected("veos", "MAPort.CreateCapture → Capture.Fetch", WHY)


class VeosResult(ResultAdapter):
    def to_canonical(self, run: dict) -> CanonicalResult:
        raise NotConnected("veos", "캡처 결과 → canonical KPI", WHY)


def adapter() -> SimulatorAdapter:
    return SimulatorAdapter(
        id="veos", name="dSPACE VEOS", version=VERSION, status="integration_candidate",
        role="dSPACE SIL 플랫폼 (ASM 차량·환경 모델, 센서는 ASM AURELION) · 통합 후보",
        interface="ASAM XIL API · Testbench MAPort (dSPACE Platform API Package)",
        scenario=VeosScenario(), execution=VeosExecution(), telemetry=VeosTelemetry(), result=VeosResult(),
        capabilities=Capabilities(scenario_formats=list(VeosScenario.formats), execution=["sync"], can_stop=True,
                                  telemetry="XIL Capture (모델 변수, MDF로 저장 가능)", video="미정 (ASM AURELION 시각화)",
                                  sensors="ASM AURELION (카메라·레이더·라이다) — 매핑 안 함"),
        mapping=[
            {"adapter": "Scenario", "reference": "MAPort.LoadConfiguration(path) · Configure(config, forceConfig) · Write(variable, value)", "status": "매핑만"},
            {"adapter": "Execution", "reference": "MAPort.StartSimulation() · StopSimulation() · getState() (eSIMULATION_RUNNING / eSIMULATION_STOPPED / eDISCONNECTED)", "status": "매핑만"},
            {"adapter": "Telemetry", "reference": "MAPort.CreateCapture(taskName) → Capture.setVariables → Start(writer) → Fetch(true) / getCaptureResult()", "status": "매핑만 (변수 경로는 예시)"},
            {"adapter": "Result", "reference": "캡처한 신호 → canonical tick → handoff.kpi_eval (플랫폼 쪽, 시뮬레이터와 무관)", "status": "매핑만"},
        ],
        references=[
            {"title": "ASAM XIL (Generic Simulator Interface)", "url": "https://www.asam.net/standards/detail/xil/"},
            {"title": "dSPACE Platform API Package (VEOS XIL MAPort)", "url": "https://www.dspace.com/en/ltd/home/products/sw/test_automation_software/platform_api_package.cfm"},
            {"title": "MathWorks: Classes and Methods of ASAM XIL API (MAPort, Capture)", "url": "https://www.mathworks.com/help/slrealtime/ug/classes-and-methods-of-asam-xil-api.html"},
            {"title": "Typhoon HIL: ASAM XIL API Python guide (MAPort 상태)", "url": "https://typhoon-hil.com/documentation/typhoon-hil-software-manual/concepts/asam_xil_api_python_guide.html"},
            {"title": "dSPACE AURELION", "url": "https://www.dspace.com/en/ltd/home/products/sw/experimentandvisualization/aurelion_sensor-realistic_sim.cfm"},
        ],
        notes=["연결되지 않았어요. 어떤 호출이든 NotConnected를 내고, 결과를 만들지 않아요.",
               "변수 경로는 예시예요. 실제 ASM 모델의 변수 이름으로 바꿔야 해요."],
        live=lambda services, tenant: {"ok": False, "label": "미연결 · 통합 후보"},
    )
