"""Measured runtime: Perception and Planning in their own OS processes, real clocks.

Unlike runtime.scheduler (virtual timing from a workload), nothing here is
generated. The world runs in the main process paced to wall time; every
50 ms it hands a sensor frame to the Perception process; Perception
publishes object states to the Planning process; a receiver thread in
Planning stamps each message the moment it arrives; Planning wakes on its
own 50 ms schedule, uses the newest message it has, and sends the command
back to the main process, which applies it through Control.

All stamps are time.perf_counter_ns(), which is one system-wide clock on
Windows (QPC) and Linux (CLOCK_MONOTONIC), relative to an epoch taken by the
main process. Records use the telemetry schema, so the same analysis runs on
measured and on virtual runs.
"""

from __future__ import annotations

import multiprocessing as mp
import queue
import threading
import time
from dataclasses import asdict

from autonomy.control import AccelPID, plant_acceleration
from autonomy.interfaces import PlanningInput, PlanningOutput, WorldTruth
from autonomy.perception import perceive
from autonomy.planning import plan
from telemetry.recorder import TelemetryRecorder
from telemetry.trace_schema import TraceRecord

STEP_S = 0.01
PERIOD_S = 0.05
PLANNING_OFFSET_S = 0.02


def _now(epoch_ns: int) -> float:
    return (time.perf_counter_ns() - epoch_ns) / 1e9


def _burn(ms: float) -> None:
    end = time.perf_counter() + ms / 1000
    while time.perf_counter() < end:
        pass


def _perception_proc(epoch, ready, frames, out, records, load_ms: float) -> None:
    ready.put("perception")
    epoch_ns = epoch.get()
    rows = []
    while True:
        frame = frames.get()
        if frame is None:
            break
        start = _now(epoch_ns)
        truth = WorldTruth(**frame["truth"])
        obj = perceive(truth, frame["seq"])
        if load_ms:
            _burn(load_ms)
        end = _now(epoch_ns)
        mid = f"P{frame['seq']:03d}"
        out.put({"mid": mid, "seq": frame["seq"], "payload": asdict(obj) if obj else None, "sample_wall": frame["sample_wall"],
                 "ego_v": truth.ego_v, "publish": end})
        rows.append(asdict(TraceRecord("perception", frame["sim_t"], end, frame["scheduled"], start, end, mid, end, None, None,
                                       {"sample_wall": frame["sample_wall"]}, asdict(obj) if obj else {},
                                       {"compute_ms": round((end - start) * 1000, 3)})))
    out.put(None)
    records.put(("perception", rows))


def _planning_proc(epoch, ready, inbox, commands, records, duration: float, staleness_guard: bool) -> None:
    ready.put("planning")
    epoch_ns = epoch.get()
    latest: dict = {}
    received: list[dict] = []
    lock = threading.Lock()

    def receiver():
        while True:
            msg = inbox.get()
            if msg is None:
                return
            msg["receive"] = _now(epoch_ns)
            with lock:
                received.append(msg)
                if not latest or msg["seq"] > latest["seq"]:
                    latest.clear()
                    latest.update(msg)

    thread = threading.Thread(target=receiver, daemon=True)
    thread.start()
    rows = []
    k = 0
    while True:
        scheduled = PLANNING_OFFSET_S + k * PERIOD_S
        if scheduled > duration:
            break
        wait = scheduled - _now(epoch_ns)
        if wait > 0:
            time.sleep(wait)
        start = _now(epoch_ns)
        with lock:
            msg = dict(latest) if latest else None
        obj = None
        if msg and msg["payload"]:
            from autonomy.interfaces import ObjectState

            obj = ObjectState(**msg["payload"])
        ego_v = msg["ego_v"] if msg else 60 / 3.6
        inp = PlanningInput(round(start, 6), ego_v, obj)
        out = plan(inp, staleness_guard=staleness_guard)
        end = _now(epoch_ns)
        lid = f"L{k:03d}"
        commands.put({"lid": lid, "out": asdict(out), "end": end})
        age = (start - msg["sample_wall"]) if msg else None
        rows.append(asdict(TraceRecord(
            "planning", start, end, round(scheduled, 6), start, end, lid, end, None, msg["mid"] if msg else None,
            {"ego_velocity": ego_v, "object_state": msg["payload"] if msg else None}, asdict(out),
            {"latest_available_id": msg["mid"] if msg else None, "data_age_ms": round(age * 1000, 3) if age is not None else None,
             "deadline_miss": end > scheduled + PERIOD_S, "consumption": "measured", "staleness_guard": staleness_guard})))
        k += 1
    thread.join(timeout=2.0)
    with lock:
        arrivals = [{"mid": m["mid"], "publish": m["publish"], "receive": m["receive"], "sample_wall": m["sample_wall"]} for m in received]
    records.put(("planning", rows))
    records.put(("arrivals", arrivals))


def _stress_proc(stop) -> None:
    x = 0
    while not stop.is_set():
        for i in range(10000):
            x += i * i


def run_measured(world, *, duration: float, perception_load_ms: float = 0.0, stress: int = 0,
                 staleness_guard: bool = False) -> dict:
    ctx = mp.get_context("spawn")
    frames, to_planning, commands, records = ctx.Queue(), ctx.Queue(), ctx.Queue(), ctx.Queue()
    stop = ctx.Event()
    burners = [ctx.Process(target=_stress_proc, args=(stop,), daemon=True) for _ in range(stress)]
    for b in burners:
        b.start()
    epoch_q, ready = ctx.Queue(), ctx.Queue()
    perc = ctx.Process(target=_perception_proc, args=(epoch_q, ready, frames, to_planning, records, perception_load_ms))
    planner = ctx.Process(target=_planning_proc, args=(epoch_q, ready, to_planning, commands, records, duration, staleness_guard))
    perc.start()
    planner.start()
    # Time 0 starts only after both processes are up, so start-up time never counts as latency.
    for _ in range(2):
        ready.get(timeout=120)
    epoch_ns = time.perf_counter_ns() + int(0.5e9)
    epoch_q.put(epoch_ns)
    epoch_q.put(epoch_ns)
    rec = TelemetryRecorder()
    pid = AccelPID()
    applied = PlanningOutput(0.0, False)
    applied_id = None
    command_log = []
    seq = 0
    step = 0
    try:
        while True:
            sim_t = round(step * STEP_S, 6)
            if sim_t > duration + 1e-9:
                break
            wait = sim_t - _now(epoch_ns)
            if wait > 0:
                time.sleep(wait)
            truth = world.truth(sim_t)
            if seq * PERIOD_S <= sim_t + 1e-9:
                frames.put({"seq": seq, "sim_t": sim_t, "scheduled": round(seq * PERIOD_S, 6), "sample_wall": _now(epoch_ns),
                            "truth": asdict(truth)})
                seq += 1
            while True:
                try:
                    cmd = commands.get_nowait()
                except queue.Empty:
                    break
                applied, applied_id = PlanningOutput(**cmd["out"]), cmd["lid"]
                command_log.append({"lid": cmd["lid"], "planning_end": cmd["end"], "applied": _now(epoch_ns)})
            command = pid(applied.target_acceleration, truth.ego_a, STEP_S)
            rec.world({"t": sim_t, "wall": _now(epoch_ns), "ego_s": round(truth.ego_s, 4), "ego_v": round(truth.ego_v, 4),
                       "ego_a": round(truth.ego_a, 4), "lead_s": round(truth.lead_s, 4), "lead_v": round(truth.lead_v, 4),
                       "lead_in_lane": truth.lead_in_lane, "gap": round(truth.lead_s - truth.ego_s - truth.vehicle_length, 4),
                       "target_accel": applied.target_acceleration, "command_id": applied_id,
                       "throttle": round(command.throttle, 4), "brake": round(command.brake, 4)})
            world.apply(plant_acceleration(command), STEP_S)
            step += 1
    finally:
        frames.put(None)
        stop.set()
        collected = {}
        for _ in range(3):
            try:
                name, rows = records.get(timeout=10)
                collected[name] = rows
            except queue.Empty:
                break
        for proc in (perc, planner, *burners):
            proc.join(timeout=5)
            if proc.is_alive():
                proc.terminate()
    arrivals = {a["mid"]: a for a in collected.get("arrivals", [])}
    perception = collected.get("perception", [])
    for row in perception:
        arrival = arrivals.get(row["message_id"])
        row["receive_time"] = arrival["receive"] if arrival else None
    return {"perception": perception, "planning": collected.get("planning", []), "truth": rec.truth, "commands": command_log}
