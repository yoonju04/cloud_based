"""Spawn entry points. Environment is set before NumPy is imported in the child."""

from __future__ import annotations

import os

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["NUMEXPR_NUM_THREADS"] = "1"


def perception_worker(stop, state_array, out_queue, intensity: str, min_overrun_s: float, start_sequence: int, ready) -> None:
    """Sample the shared vehicle state and publish an ObjectState when the job finishes.

    The world clock is not in this process. A long job simply publishes late.
    """
    import time

    from autonomy.perception import perceive, warmup

    warmup(intensity if intensity in ("light", "heavy") else "light")
    ready.set()
    sequence = int(start_sequence)
    while not stop.is_set():
        with state_array.get_lock():
            sim_ms = int(state_array[0])
            ego_x = float(state_array[1])
            ego_v = float(state_array[2])
            lead_x = float(state_array[3])
            lead_v = float(state_array[4])
        start_mono = time.monotonic()
        start_perf = time.perf_counter()
        sequence += 1
        try:
            estimated = perceive(
                ego_x,
                ego_v,
                lead_x,
                lead_v,
                sim_ms / 1000.0,
                sequence,
                intensity=intensity,
                min_duration_s=min_overrun_s,
            )
        except Exception as exc:  # pragma: no cover - surfaced to the parent queue
            out_queue.put({"kind": "perception_error", "error": repr(exc)})
            return
        end_mono = time.monotonic()
        end_perf = time.perf_counter()
        out_queue.put(
            {
                "kind": "perception_message",
                "message_id": f"P{sequence}",
                "sequence_id": sequence,
                "simulation_time_ms": sim_ms,
                "simulation_time": sim_ms / 1000.0,
                "distance": float(estimated.distance),
                "relative_velocity": float(estimated.relative_velocity),
                "execution_start": start_mono,
                "execution_end": end_mono,
                "duration_s": end_perf - start_perf,
                "publish_time": end_mono,
                "sample_ego_x": ego_x,
                "sample_ego_v": ego_v,
                "sample_lead_x": lead_x,
                "sample_lead_v": lead_v,
            }
        )
        if min_overrun_s <= 0.0 and not stop.is_set():
            remain = 0.025 - (end_perf - start_perf)
            if remain > 0.0:
                time.sleep(remain)
