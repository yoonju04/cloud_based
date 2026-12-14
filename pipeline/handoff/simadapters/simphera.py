"""dSPACE SIMPHERA adapter (통합 후보 · 미연결): mapped onto SIMPHERA's REST concepts, not connected.

What is public: SIMPHERA has a REST API with an interactive API documentation page on each
instance; items (projects and the resources in them) are created, read, updated and deleted by
identifier, with role-based access. Validate creates test suites, turns parameter variation into
concrete test cases, runs them in parallel in the cloud and analyses the results. The exact endpoint
paths and schemas are in the instance's API documentation (behind a dSPACE login), so the paths here
are concepts, not endpoints. ASM AURELION adds sensor simulation and 3D environments to SIMPHERA.

Interface mapping (docs/simulator-adapter-layer.md):
  ScenarioAdapter   canonical scenario -> a SIMPHERA scenario item in a project (OpenSCENARIO-based)
                    + the parameter value as one point of a test suite's parameter variation
  ExecutionAdapter  start a test suite execution (job) for that concrete test case; poll its state
  TelemetryAdapter  the execution's recorded signals -> canonical ticks (canonical.UNITS)
  ResultAdapter     the test case result -> canonical verdict; KPI recomputed by handoff.kpi_eval

Every call raises NotConnected. Note: the platform's "SIMPHERA" look and the
/v1/integrations/simphera/runs stand-in (a folder of run JSON) are not a SIMPHERA connection.
"""

from __future__ import annotations

import os

from handoff.simadapters.base import (Capabilities, ExecutionAdapter, NotConnected, ResultAdapter, RunContext, RunHandle, ScenarioAdapter,
                                      SimulatorAdapter, TelemetryAdapter)
from handoff.simadapters.canonical import CanonicalResult, CanonicalScenario, CanonicalTelemetry

VERSION = "0.1.0-draft"
BASE_ENV = "SIMPHERA_BASE_URL"


def _why() -> str:
    if not os.environ.get(BASE_ENV):
        return f"SIMPHERA 인스턴스 주소({BASE_ENV})와 계정이 없어요"
    return "인스턴스 API 문서의 REST 계약(경로·스키마)을 아직 확인·구현하지 않았어요"


# REST concepts (paths are deliberately not invented; see the instance's interactive API documentation)
REST_CONCEPTS = [
    {"concept": "project", "use": "모든 항목의 범위 (식별자로 접근)"},
    {"concept": "scenario", "use": "OpenSCENARIO 기반 장면 항목 (Prepare)"},
    {"concept": "test suite + parameter variation", "use": "파라미터 변형으로 구체 테스트 케이스 생성 (Validate)"},
    {"concept": "execution / job", "use": "테스트 실행 시작·상태 조회 (클라우드에서 병렬 실행)"},
    {"concept": "result", "use": "테스트 케이스 판정과 기록 신호 (Validate 결과 분석)"},
]


class SimpheraScenario(ScenarioAdapter):
    formats = ("SIMPHERA scenario 항목 (OpenSCENARIO 기반)", "test suite 파라미터 변형")

    def prepare(self, scenario: CanonicalScenario) -> dict:
        raise NotConnected("simphera", "scenario / test suite 항목 만들기 (REST)", _why())


class SimpheraExecution(ExecutionAdapter):
    modes = ("queue",)

    def start(self, scenario: CanonicalScenario, ctx: RunContext) -> RunHandle:
        raise NotConnected("simphera", "test suite 실행 시작 (REST)", _why())

    def status(self, run_id: str, ctx: RunContext) -> RunHandle:
        raise NotConnected("simphera", "실행 상태 조회 (REST)", _why())

    def stop(self, run_id: str, ctx: RunContext) -> RunHandle:
        raise NotConnected("simphera", "실행 중단 (REST)", _why())


class SimpheraTelemetry(TelemetryAdapter):
    signal_map = {"<실행 기록 신호: 자차 속도>": "ego.speed", "<실행 기록 신호: 가속도 요청>": "ego.accel_request",
                  "<실행 기록 신호: 대상 거리>": "target.gap", "<실행 기록 신호: 대상 횡거리>": "target.lateral",
                  "<실행 기록 신호: 대상 속도>": "target.speed"}

    def to_canonical(self, run: dict) -> CanonicalTelemetry:
        raise NotConnected("simphera", "실행 기록 신호 받기 (REST)", _why())


class SimpheraResult(ResultAdapter):
    def to_canonical(self, run: dict) -> CanonicalResult:
        raise NotConnected("simphera", "테스트 케이스 결과 받기 (REST)", _why())


def adapter() -> SimulatorAdapter:
    return SimulatorAdapter(
        id="simphera", name="dSPACE SIMPHERA", version=VERSION, status="integration_candidate",
        role="dSPACE 클라우드 시뮬레이션·검증 (Prepare · Simulate · Validate, 센서는 ASM AURELION) · 통합 후보",
        interface="SIMPHERA REST API (인스턴스의 대화형 API 문서)",
        scenario=SimpheraScenario(), execution=SimpheraExecution(), telemetry=SimpheraTelemetry(), result=SimpheraResult(),
        capabilities=Capabilities(scenario_formats=list(SimpheraScenario.formats), execution=["queue"], can_stop=True,
                                  telemetry="실행 기록 신호 (형식 미확인)", video="미정", sensors="ASM AURELION — 매핑 안 함"),
        mapping=[
            {"adapter": "Scenario", "reference": "project 안의 scenario 항목 + test suite 파라미터 변형 → 구체 테스트 케이스", "status": "개념 매핑만"},
            {"adapter": "Execution", "reference": "test suite 실행(job) 시작 · 상태 조회 · 중단 (식별자로 접근)", "status": "개념 매핑만"},
            {"adapter": "Telemetry", "reference": "실행 기록 신호 → canonical tick (단위 변환)", "status": "개념 매핑만"},
            {"adapter": "Result", "reference": "테스트 케이스 결과 → canonical 판정 (KPI는 handoff.kpi_eval로 다시 계산)", "status": "개념 매핑만"},
        ],
        references=[
            {"title": "dSPACE SIMPHERA", "url": "https://www.dspace.com/en/pub/home/products/sw/simulation_software/simphera.cfm"},
            {"title": "SIMPHERA: Using the API (dSPACE 도움말, 로그인 필요)", "url": "https://www.dspace.com/en/inc/home/support/documentation.cfm?Language=en-us&Release=RLS2023-A&externalid=Topic_c58f34b6-1b6e-46b4-a43a-439fbdc37192_--_&helpsetid=SIMPHERAUsingTheAPI"},
            {"title": "dSPACE AURELION", "url": "https://www.dspace.com/en/ltd/home/products/sw/experimentandvisualization/aurelion_sensor-realistic_sim.cfm"},
        ],
        notes=["연결되지 않았어요. 어떤 호출이든 NotConnected를 내고, 결과를 만들지 않아요.",
               "REST 경로는 공개 자료에 없어서 만들어 넣지 않았어요. 인스턴스의 API 문서로 확인해야 해요.",
               "이 웹 화면의 SIMPHERA 스타일과 /v1/integrations/simphera/runs(실행 JSON 폴더)는 SIMPHERA 연결이 아니에요."],
        live=lambda services, tenant: {"ok": False, "label": "미연결 · 통합 후보"},
    )
