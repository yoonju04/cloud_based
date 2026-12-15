"""CARLA adapter (현재 PoC · 연결됨): wraps the CARLA job queue and the runner that exist today.

Scenario   the job bundle the runner claims (scenario, parameter, seed, edited code: handoff.carla_jobs.claim)
Execution  queue: handoff.carla_jobs.enqueue -> runner/carla_runner.py (test PC, GPU) claims it and runs
           python -m handoff.rerun_local --backend carla (real CARLA 0.9.16, filmed) -> /v1/runner/.../result
Telemetry  fidelity ticks (CarlaWorld reads the actors each synchronous tick) -> canonical
Result     handoff.kpi_eval for the canonical verdict; carla_jobs.summarize stays the job panel's summary

The runner HTTP API (/v1/runner/heartbeat, claim, progress, fail, result) is unchanged; this adapter
only calls the server-side functions behind it.
"""

from __future__ import annotations

import json

from handoff.simadapters.base import Capabilities, ExecutionAdapter, NotSupported, RunContext, RunHandle, ScenarioAdapter, SimulatorAdapter
from handoff.simadapters.canonical import CanonicalScenario
from handoff.simadapters.fidelity_common import FidelityResult, FidelityTelemetry

VERSION = "1.0.0"
STATE = {"queued": "queued", "running": "running", "done": "done", "failed": "failed"}


class CarlaScenario(ScenarioAdapter):
    formats = ("fidelity scenario → CARLA actors (Town04_Opt 직선 구간)", "runner job bundle (JSON)")

    def prepare(self, scenario: CanonicalScenario) -> dict:
        from handoff import codeflow

        return {"capsule_key": None, "version": None, "code_sha": codeflow.digest(json.dumps(scenario.overrides, sort_keys=True)),
                "scenario": scenario.key, "parameter_value": scenario.parameter_value, "seed": scenario.seed, "overrides": scenario.overrides,
                "command": "python -m handoff.rerun_local <bundle> --backend carla --level " + scenario.level}


class CarlaExecution(ExecutionAdapter):
    modes = ("queue",)

    @staticmethod
    def _handle(job: dict) -> RunHandle:
        return RunHandle("carla", job["id"], "queue", STATE.get(job["state"], "failed"), job.get("message", ""), native=job)

    def start(self, scenario: CanonicalScenario, ctx: RunContext) -> RunHandle:
        from handoff import carla_jobs

        if scenario.level != "sil":
            raise NotSupported("CARLA 작업은 SIL 조건으로만 돌려요 (carla_jobs level='sil')")
        job = carla_jobs.enqueue(ctx.services, ctx.tenant, origin=ctx.origin, scenario=scenario.key, value=scenario.parameter_value, seed=scenario.seed,
                                 overrides=scenario.overrides, by=ctx.by, capsule_key=ctx.capsule_key, version=ctx.version, extra=ctx.extra or None)
        return self._handle(job)

    def status(self, run_id: str, ctx: RunContext) -> RunHandle:
        from handoff import carla_jobs

        job = carla_jobs.get_job(ctx.services, ctx.tenant, run_id)
        if job is None:
            raise KeyError(f"없는 CARLA 작업이에요: {run_id}")
        return self._handle(job)

    def stop(self, run_id: str, ctx: RunContext) -> RunHandle:
        raise NotSupported("지금 CARLA 실행기(PoC)에는 작업 중단 API가 없어요. 3분 동안 응답이 없으면 서버가 실패로 처리해요")


class CarlaResult(FidelityResult):
    def __init__(self) -> None:
        super().__init__("carla", VERSION)

    @staticmethod
    def summarize(run: dict) -> dict:
        """The CARLA job panel's summary, exactly as before (handoff.carla_jobs.summarize)."""
        from handoff import carla_jobs

        return carla_jobs.summarize(run)


def live(services, tenant: str) -> dict:
    from handoff import carla_jobs

    if services is None:
        return {"ok": False, "label": "서버 정보 없이 확인할 수 없어요"}
    found = carla_jobs.status(services, tenant, limit=1)
    runner = found.get("runner")
    if found["online"] and runner:
        label = f"● 연결됨 · {runner['name']}"
    elif runner:
        label = f"● 실행기 오프라인 · 마지막 신호 {round(runner['age_s'])}초 전"
    else:
        label = "● 실행기가 아직 연결된 적 없어요"
    return {"ok": bool(found["online"]), "label": label, "runner": runner and {k: runner[k] for k in ("name", "age_s", "online")},
            "queued": found["queued"], "runner_label": found["label"], "token_configured": found["token_configured"]}


def adapter() -> SimulatorAdapter:
    return SimulatorAdapter(
        id="carla", name="CARLA", version=VERSION, status="poc_connected",
        role="클라우드 SIL 시뮬레이터 (현재 PoC · 실행기는 사내 PC GPU, AWS GPU 서버 승인 후 이전 예정)",
        interface="작업 큐 + 실행기 HTTP API (/v1/runner/*) · CARLA Python API 0.9.16 (동기 모드)",
        scenario=CarlaScenario(), execution=CarlaExecution(), telemetry=FidelityTelemetry("carla", VERSION), result=CarlaResult(),
        capabilities=Capabilities(scenario_formats=list(CarlaScenario.formats), execution=["queue"], can_stop=False,
                                  telemetry="40 Hz fidelity ticks (CARLA 동기 tick, 실제 차량 동역학)", video="자차 추적 카메라 MP4 (실행기가 녹화 → S3)",
                                  conditions=["sil"], sensors="가림 판정은 fidelity 모델 (CARLA 센서 미사용)"),
        matches=("carla",),
        mapping=[
            {"adapter": "Scenario", "does": "작업 묶음(장면·값·seed·코드)", "code": "handoff.carla_jobs.claim → bundle"},
            {"adapter": "Execution", "does": "큐 등록 → 실행기가 가져가 실행", "code": "handoff.carla_jobs.enqueue · runner/carla_runner.py · handoff.rerun_local"},
            {"adapter": "Telemetry", "does": "CARLA 액터 상태 → 40 Hz tick", "code": "fidelity.world_carla.CarlaWorld"},
            {"adapter": "Result", "does": "판정·최소 간격·TTC", "code": "handoff.kpi_eval.evaluate (패널 요약: carla_jobs.summarize)"},
        ],
        references=[{"title": "CARLA 0.9.16 Python API", "url": "https://carla.readthedocs.io/en/0.9.16/python_api/"}],
        notes=["실행기 HTTP API와 작업 흐름은 그대로예요. 어댑터는 서버 쪽 함수를 감싸기만 해요."],
        live=live,
    )
