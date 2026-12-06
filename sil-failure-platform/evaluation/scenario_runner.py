"""AEB hard-brake scenario used by the local run and the cloud SIL run.

Straight single lane. Ego and lead start at 16.67 m/s with a 32 m gap.
At t=2.0 s the lead brakes at -6.5 m/s^2 until it stops. Planning is the
shared TTC function. Only the perception schedule changes between runs.
"""

from __future__ import annotations

from adapters.scenario import ScenarioParams, parse_xosc
from runtime.results import RunBundle
from runtime.scheduler import run_realtime
from runtime.simulation import run_logical


def load_params(xosc_path=None) -> ScenarioParams:
    return parse_xosc(xosc_path)


def run_logical_scenario(
    *,
    delay_ms: int = 0,
    timeline: list[dict] | None = None,
    duration_ms: int = 8500,
    params: ScenarioParams | None = None,
    name: str = "logical",
    mode: str = "logical",
    seed: int = 147,
) -> RunBundle:
    scenario = params if params is not None else load_params()
    return run_logical(
        scenario,
        delay_ms=delay_ms,
        timeline=timeline,
        duration_ms=duration_ms,
        name=name,
        mode=mode,
        seed=seed,
    )


def run_realtime_scenario(
    *,
    duration_s: float = 8.5,
    intensity: str = "light",
    min_overrun_s: float = 0.0,
    workload_count: int = 0,
    backend: str = "esmini",
    params: ScenarioParams | None = None,
    name: str = "realtime",
    mode: str = "realtime",
    seed: int = 147,
    carla_host: str = "localhost",
    carla_port: int = 2000,
    allow_carla_mock: bool = False,
    verbose: bool = False,
) -> RunBundle:
    scenario = params if params is not None else load_params()
    return run_realtime(
        scenario,
        duration_s=duration_s,
        intensity=intensity,
        min_overrun_s=min_overrun_s,
        workload_count=workload_count,
        backend=backend,
        seed=seed,
        name=name,
        mode=mode,
        carla_host=carla_host,
        carla_port=carla_port,
        allow_carla_mock=allow_carla_mock,
        verbose=verbose,
    )
