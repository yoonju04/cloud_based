"""What esmini, CARLA and the internal Python world share: they all run fidelity.run.run.

fidelity.run.run drives the same Stack against a World (PythonWorld, EsminiWorld, CarlaWorld) and
records every tick in the canonical names and SI units already, so the telemetry and result
adapters of these three are thin: they wrap the existing conversion (handoff.convert._tick) and the
existing KPI (handoff.kpi_eval). Runs on the server go through handoff.sandbox.run_jobs, the child
process the server reruns already use.
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict

from handoff import kpi_eval
from handoff.models import AdapterStamp
from handoff.simadapters.base import ExecutionAdapter, NotSupported, ResultAdapter, RunContext, RunHandle, TelemetryAdapter
from handoff.simadapters.canonical import CanonicalResult, CanonicalScenario, CanonicalTelemetry, tick_of

DT_S = 0.025  # fidelity.scenarios.DT_S (40 Hz)

# fidelity tick field -> canonical signal (identity in meaning; the names were canonical from the start)
FIDELITY_SIGNALS = {
    "t": "time", "ego_speed": "ego.speed", "request": "ego.accel_request", "visible": "perception.visible",
    "sensor_frame": "perception.sensor_frame", "cars.<name>.gap": "target.gap", "cars.<name>.lateral": "target.lateral",
    "cars.<name>.speed": "target.speed",
}


def make_stamp(simulator_id: str, version: str, label: str = "") -> AdapterStamp:
    """The registered adapter's stamp (one source of truth: SimulatorAdapter.stamp)."""
    from handoff.simadapters.registry import get

    return get(simulator_id).stamp(label)


class FidelityTelemetry(TelemetryAdapter):
    signal_map = FIDELITY_SIGNALS

    def __init__(self, simulator_id: str, version: str) -> None:
        self.simulator_id, self.version = simulator_id, version

    def to_canonical(self, run: dict) -> CanonicalTelemetry:
        label = str(run.get("simulator") or "")
        return CanonicalTelemetry(simulator=label, adapter=make_stamp(self.simulator_id, self.version, label), dt_s=DT_S,
                                  ticks=[tick_of(row) for row in run.get("ticks") or []])


class FidelityResult(ResultAdapter):
    def __init__(self, simulator_id: str, version: str) -> None:
        self.simulator_id, self.version = simulator_id, version

    def to_canonical(self, run: dict) -> CanonicalResult:
        kpi = kpi_eval.evaluate(run)  # the one evaluation the server and the local esmini package share
        label = str(run.get("simulator") or "")
        return CanonicalResult(verdict=kpi["verdict"], raw_verdict=kpi["raw_verdict"], collision=kpi["collision"], contact_s=kpi["contact_s"],
                               contact_speed_mps=kpi["contact_speed_mps"], min_gap_m=kpi["min_gap_m"], min_ttc_s=kpi["min_ttc_s"],
                               min_ttc_at_s=kpi["min_ttc_at_s"], brake_request_s=kpi["brake_request_s"], phantom_brake=kpi["phantom_brake"],
                               simulator=label, ticks=kpi["ticks"], adapter=make_stamp(self.simulator_id, self.version, label))


class SandboxExecution(ExecutionAdapter):
    """Synchronous: one run of fidelity.run.run with the given backend, in a fresh child process (handoff.sandbox.run_jobs)."""

    modes = ("sync",)
    KEEP = 32

    def __init__(self, simulator_id: str, backend: str) -> None:
        self.simulator_id, self.backend = simulator_id, backend
        self._done: OrderedDict[str, RunHandle] = OrderedDict()
        self._lock = threading.Lock()

    def job(self, scenario: CanonicalScenario) -> dict:
        return {"id": scenario.level, "scenario": scenario.key, "value": scenario.parameter_value, "seed": scenario.seed,
                "realism": scenario.level, "backend": self.backend}

    def start(self, scenario: CanonicalScenario, ctx: RunContext | None = None) -> RunHandle:
        from handoff import codeflow, sandbox

        [out] = sandbox.run_jobs(scenario.overrides, [self.job(scenario)])
        sha = codeflow.digest(json.dumps(scenario.overrides, sort_keys=True))
        run_id = f"{self.simulator_id}-{scenario.key}-{scenario.level}-s{scenario.seed}-{sha}"
        if out["ok"]:
            handle = RunHandle(self.simulator_id, run_id, "sync", "done", "완료", native=out["result"])
        else:
            handle = RunHandle(self.simulator_id, run_id, "sync", "failed", out["error"], native={})
        with self._lock:
            self._done[run_id] = handle
            while len(self._done) > self.KEEP:
                self._done.popitem(last=False)
        return handle

    def status(self, run_id: str, ctx: RunContext | None = None) -> RunHandle:
        with self._lock:
            found = self._done.get(run_id)
        if found is None:
            raise KeyError(f"이 서버 프로세스가 돌린 실행이 아니에요: {run_id}")
        return found

    def stop(self, run_id: str, ctx: RunContext | None = None) -> RunHandle:
        raise NotSupported("동기 실행이라 시작하면 몇 초 안에 끝나요. 중단할 실행이 없어요")
