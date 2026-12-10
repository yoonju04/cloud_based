"""40 Hz world loop. Perception is another OS process and is never joined mid-tick.

World and control run every 25 ms. Planning runs every 50 ms and reads the
latest perception message. If the next message has not arrived, the previous
message id is consumed again and `data_age_ms` grows by 50.
"""

from __future__ import annotations

import multiprocessing as mp
import os
import queue as queue_mod
import time
from pathlib import Path

from adapters.carla_adapter import CarlaAdapter
from adapters.esmini_adapter import EsminiAdapter, KinematicAdapter
from adapters.kinematics import DT_S
from adapters.scenario import ScenarioParams
from autonomy.control import LongitudinalPID
from autonomy.interfaces import ObjectState, PlanningInput
from autonomy.planning import PlannerState, plan
from evaluation.workload_generator import start_workloads, stop_workloads
from runtime.clock import MonotonicWallClock
from runtime.message_bus import LatestValueMailbox
from runtime.results import RunBundle, apply_trajectory_metrics
from runtime.simulation import initial_state
from runtime.workers import perception_worker
from telemetry.trace_schema import make_record, snapshot_from_state

PLATFORM_ROOT = Path(__file__).resolve().parents[1]


def run_realtime(
    params: ScenarioParams,
    *,
    duration_s: float = 8.5,
    intensity: str = "light",
    min_overrun_s: float = 0.0,
    workload_count: int = 0,
    backend: str = "esmini",
    seed: int = 147,
    name: str = "realtime",
    mode: str = "realtime",
    carla_host: str = "localhost",
    carla_port: int = 2000,
    allow_carla_mock: bool = False,
    verbose: bool = False,
) -> RunBundle:
    _prepare_spawn_env()
    ctx = mp.get_context("spawn")
    adapter = _make_adapter(
        backend,
        params,
        carla_host=carla_host,
        carla_port=carla_port,
        allow_carla_mock=allow_carla_mock,
    )
    state = adapter.reset(initial_state(params))
    state_array = ctx.Array("d", [0.0, 0.0, 0.0, 0.0, 0.0])
    _write_state(state_array, state)
    message_queue = ctx.Queue()
    stop = ctx.Event()
    ready = ctx.Event()
    workloads = start_workloads(ctx, stop, workload_count) if workload_count > 0 else []
    perception = ctx.Process(
        target=perception_worker,
        name="perception",
        args=(stop, state_array, message_queue, intensity, float(min_overrun_s), 100, ready),
    )
    perception.start()
    # Import and the first BLAS touch happen before the world clock starts, so
    # data_age measures job overrun rather than interpreter startup.
    perception_ready = ready.wait(timeout=20.0)

    mailbox = LatestValueMailbox()
    bootstrap = _bootstrap_message(state)
    mailbox.publish_local(bootstrap)
    pid = LongitudinalPID()
    planner = PlannerState()
    applied = 0.0
    target = 0.0
    clock = MonotonicWallClock()
    bundle = RunBundle(
        name=name,
        simulator=getattr(adapter, "detail", adapter.name),
        mode=mode,
        seed=seed,
        params=params.to_dict(),
        initial_state={
            "ego_x": state.ego_x,
            "ego_v": state.ego_v,
            "lead_x": state.lead_x,
            "lead_v": state.lead_v,
            "gap": state.gap_m,
            "params": params.to_dict(),
        },
        perception_pid=perception.pid,
        workload_pids=[proc.pid for proc in workloads if proc.pid],
        runtime_config={
            "backend": backend,
            "intensity": intensity,
            "min_overrun_s": min_overrun_s,
            "workload_count": workload_count,
            "duration_s": duration_s,
            "dt_s": DT_S,
            "planning_hz": 20,
            "world_hz": 40,
            "seed": seed,
            "perception_ready_before_clock": perception_ready,
        },
    )
    bundle.perception_rows.append(
        {
            "simulation_time": 0.0,
            "message_id": "P100",
            "sequence_id": 100,
            "execution_start": clock.now(),
            "execution_end": clock.now(),
            "duration_s": 0.001,
            "publish_time": 0.0,
            "overrun": False,
            "data_age_ms": 0,
        }
    )

    n_ticks = int(round(duration_s / DT_S))
    wall0 = clock.now()
    try:
        for tick in range(n_ticks):
            target_wall = wall0 + tick * DT_S
            now = clock.now()
            if now < target_wall:
                time.sleep(target_wall - now)
            woke = clock.now()
            bundle.world_tick_scheduled_wall.append(target_wall)
            bundle.world_tick_wall.append(woke)
            sim_ms = state.sim_ms
            sim_s = state.sim_time_s
            _write_state(state_array, state)
            for message in _drain(message_queue):
                if message.get("kind") == "perception_error":
                    bundle.records.append(
                        make_record(
                            simulation_time=sim_s,
                            wall_clock_monotonic=woke,
                            module="perception",
                            event="error",
                            output_payload={"error": message.get("error")},
                            state_snapshot=snapshot_from_state(state.ego_x, state.ego_v, state.lead_x, state.lead_v),
                        )
                    )
                    continue
                mailbox.publish_local(message)
                duration = float(message["duration_s"])
                bundle.perception_duration_s.append(duration)
                bundle.perception_rows.append(
                    {
                        "simulation_time": message["simulation_time"],
                        "message_id": message["message_id"],
                        "sequence_id": message["sequence_id"],
                        "execution_start": message["execution_start"],
                        "execution_end": message["execution_end"],
                        "duration_s": duration,
                        "publish_time": message["publish_time"],
                        "overrun": duration > DT_S,
                        "data_age_ms": sim_ms - int(message["simulation_time_ms"]),
                    }
                )
                bundle.records.append(
                    make_record(
                        simulation_time=float(message["simulation_time"]),
                        wall_clock_monotonic=float(message["execution_end"]),
                        scheduled_time=float(message["simulation_time"]),
                        execution_start=float(message["execution_start"]),
                        execution_end=float(message["execution_end"]),
                        module="perception",
                        event="publish",
                        message_id=message["message_id"],
                        publish_time=float(message["publish_time"]),
                        receive_time=woke,
                        consumed_message_id=None,
                        data_age_ms=sim_ms - int(message["simulation_time_ms"]),
                        input_payload={
                            "ego_x": message["sample_ego_x"],
                            "ego_v": message["sample_ego_v"],
                            "lead_x": message["sample_lead_x"],
                            "lead_v": message["sample_lead_v"],
                        },
                        output_payload={
                            "distance": message["distance"],
                            "relative_velocity": message["relative_velocity"],
                            "sequence_id": message["sequence_id"],
                        },
                        state_snapshot=snapshot_from_state(
                            message["sample_ego_x"],
                            message["sample_ego_v"],
                            message["sample_lead_x"],
                            message["sample_lead_v"],
                        ),
                    )
                )

            if tick % 2 == 0:
                consumed = mailbox.consume(sim_ms)
                if consumed is not None:
                    obj = ObjectState(
                        timestamp=float(consumed["simulation_time"]),
                        sequence_id=int(consumed["sequence_id"]),
                        distance=float(consumed["distance"]),
                        relative_velocity=float(consumed["relative_velocity"]),
                    )
                    planning_input = PlanningInput(
                        timestamp=sim_s,
                        ego_velocity=state.ego_v,
                        object_state=obj,
                    )
                    plan_started = clock.now()
                    output, planner = plan(planning_input, planner)
                    plan_ended = clock.now()
                    target = output.target_acceleration
                    age = int(consumed["data_age_ms"])
                    source_ms = int(consumed["simulation_time_ms"])
                    row = {
                        "simulation_time": sim_s,
                        "simulation_time_ms": sim_ms,
                        "ego_velocity": state.ego_v,
                        "object_timestamp": obj.timestamp,
                        "sequence_id": obj.sequence_id,
                        "distance": obj.distance,
                        "relative_velocity": obj.relative_velocity,
                        "consumed_message_id": consumed["message_id"],
                        "source_simulation_time_ms": source_ms,
                        "source_simulation_time_s": source_ms / 1000.0,
                        "data_age_ms": age,
                        "stale_reconsume": bool(consumed["stale_reconsume"]),
                        "overrun": age > 50,
                        "target_acceleration": output.target_acceleration,
                        "emergency_braking": output.emergency_braking,
                    }
                    bundle.planning_rows.append(row)
                    bundle.timeline.append(
                        {
                            "simulation_time_s": sim_s,
                            "simulation_time_ms": sim_ms,
                            "consumed_message_id": consumed["message_id"],
                            "source_simulation_time_ms": source_ms,
                            "source_simulation_time_s": source_ms / 1000.0,
                            "data_age_ms": age,
                            "stale_reconsume": bool(consumed["stale_reconsume"]),
                            "overrun": age > 50,
                            "input_payload": {
                                "distance": obj.distance,
                                "relative_velocity": obj.relative_velocity,
                                "ego_velocity": state.ego_v,
                                "sequence_id": obj.sequence_id,
                            },
                            "output_payload": output.to_dict(),
                        }
                    )
                    bundle.records.append(
                        make_record(
                            simulation_time=sim_s,
                            wall_clock_monotonic=plan_ended,
                            scheduled_time=target_wall,
                            execution_start=plan_started,
                            execution_end=plan_ended,
                            module="planning",
                            event="consume",
                            message_id=consumed["message_id"],
                            publish_time=float(consumed.get("publish_time") or source_ms / 1000.0),
                            receive_time=plan_started,
                            consumed_message_id=consumed["message_id"],
                            data_age_ms=age,
                            input_payload=planning_input.to_dict(),
                            output_payload=output.to_dict(),
                            state_snapshot=snapshot_from_state(state.ego_x, state.ego_v, state.lead_x, state.lead_v),
                        )
                    )

            command = pid.step(target, applied, DT_S)
            control_done = clock.now()
            snap = snapshot_from_state(state.ego_x, state.ego_v, state.lead_x, state.lead_v)
            bundle.trajectory.append(
                {
                    "simulation_time": sim_s,
                    "gap": state.gap_m,
                    "ego_v": state.ego_v,
                    "lead_v": state.lead_v,
                    "ego_x": state.ego_x,
                    "lead_x": state.lead_x,
                    "ego_accel": applied,
                    "target_accel": target,
                }
            )
            bundle.records.append(
                make_record(
                    simulation_time=sim_s,
                    wall_clock_monotonic=control_done,
                    scheduled_time=target_wall,
                    execution_start=woke,
                    execution_end=control_done,
                    module="control",
                    event="execute",
                    message_id=None,
                    publish_time=None,
                    receive_time=None,
                    consumed_message_id=None,
                    data_age_ms=None,
                    input_payload={"target_acceleration": target, "measured_acceleration": applied},
                    output_payload=command.to_dict(),
                    state_snapshot=snap,
                )
            )
            bundle.records.append(
                make_record(
                    simulation_time=sim_s,
                    wall_clock_monotonic=woke,
                    scheduled_time=target_wall,
                    execution_start=woke,
                    execution_end=woke,
                    module="world",
                    event="tick",
                    message_id=None,
                    publish_time=None,
                    receive_time=None,
                    consumed_message_id=None,
                    data_age_ms=None,
                    input_payload={"ego_accel_applied": applied},
                    output_payload={"tick": tick},
                    state_snapshot=snap,
                )
            )
            # Advance the world with the acceleration commanded on the previous tick.
            # Perception is not joined. The adapter tick returns as soon as the plant steps.
            state = adapter.step(applied, DT_S)
            applied = command.acceleration
            if verbose and tick % 40 == 0:
                print(
                    f"  t={sim_s:4.2f}s gap={snap['gap']:6.2f} m ego_v={state.ego_v:5.2f} "
                    f"target_a={target:5.2f} age_ms={bundle.planning_rows[-1]['data_age_ms'] if bundle.planning_rows else 0}",
                    flush=True,
                )
    finally:
        stop.set()
        perception.join(timeout=3.0)
        if perception.is_alive():
            perception.terminate()
            perception.join(timeout=1.0)
        stop_workloads(workloads)
        adapter.close()
        # Drain anything published while we were stopping.
        for message in _drain(message_queue):
            if message.get("kind") == "perception_message":
                bundle.perception_duration_s.append(float(message["duration_s"]))

    bundle.perception_pid = perception.pid
    return apply_trajectory_metrics(bundle)


def _bootstrap_message(state) -> dict:
    return {
        "kind": "perception_message",
        "message_id": "P100",
        "sequence_id": 100,
        "simulation_time_ms": 0,
        "simulation_time": 0.0,
        "distance": state.gap_m,
        "relative_velocity": state.relative_velocity_mps,
        "execution_start": 0.0,
        "execution_end": 0.0,
        "duration_s": 0.001,
        "publish_time": 0.0,
        "sample_ego_x": state.ego_x,
        "sample_ego_v": state.ego_v,
        "sample_lead_x": state.lead_x,
        "sample_lead_v": state.lead_v,
    }


def _write_state(state_array, state) -> None:
    with state_array.get_lock():
        state_array[0] = float(state.sim_ms)
        state_array[1] = float(state.ego_x)
        state_array[2] = float(state.ego_v)
        state_array[3] = float(state.lead_x)
        state_array[4] = float(state.lead_v)


def _drain(message_queue) -> list[dict]:
    messages = []
    while True:
        try:
            messages.append(message_queue.get_nowait())
        except queue_mod.Empty:
            return messages


def _prepare_spawn_env() -> None:
    root = str(PLATFORM_ROOT)
    current = os.environ.get("PYTHONPATH", "")
    parts = [root] + ([current] if current else [])
    os.environ["PYTHONPATH"] = os.pathsep.join(parts)
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    os.environ["NUMEXPR_NUM_THREADS"] = "1"


def _make_adapter(backend: str, params: ScenarioParams, *, carla_host: str, carla_port: int, allow_carla_mock: bool):
    if backend == "kinematic":
        return KinematicAdapter(params)
    if backend == "esmini":
        return EsminiAdapter(params=params)
    if backend == "carla":
        adapter = CarlaAdapter(
            host=carla_host,
            port=carla_port,
            allow_mock=allow_carla_mock,
            params=params,
        )
        adapter.connect()
        return adapter
    raise ValueError(f"unknown backend: {backend}")
