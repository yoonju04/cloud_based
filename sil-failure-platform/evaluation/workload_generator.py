"""Background processes that compete for CPU with perception.

Workers run at a lower nice value so the sleeping world loop keeps its 25 ms
cadence. The load is real user-time, not a sleep.
"""

from __future__ import annotations

import math
import os
import time


def default_workload_count() -> int:
    cpus = os.cpu_count() or 2
    return max(4, min(12, cpus * 2))


def benchmark_workload_count() -> int:
    """More burners than cores, so a free core cannot hide the slowdown.

    A 22-core PC with only 16 workers still has idle cores, and the measured
    call does not get slower. Two processes per core saturates the machine.
    The floor of 16 keeps a 4-core runner oversubscribed enough to see it.
    """
    cpus = os.cpu_count() or 2
    return max(16, cpus * 2)


def burn_worker(stop) -> None:
    # Same scheduling priority as perception so the cores are actually shared.
    # The world loop spends almost all of its time in sleep, which still wakes
    # on the 25 ms boundary under this load.
    try:
        os.nice(0)
    except (AttributeError, OSError):
        pass
    acc = 0.2
    while not stop.is_set():
        acc = math.fmod(acc * 1.0000023 + 0.000013, 1.0)


def start_workloads(ctx, stop, count: int) -> list:
    processes = []
    for index in range(count):
        proc = ctx.Process(target=burn_worker, name=f"bg-load-{index}", args=(stop,))
        proc.start()
        processes.append(proc)
    if processes:
        time.sleep(0.05)
    return processes


def stop_workloads(processes: list) -> None:
    for proc in processes:
        if proc.is_alive():
            proc.join(timeout=0.5)
        if proc.is_alive():
            proc.terminate()
            proc.join(timeout=0.5)


def measure_perception_durations(intensity: str, repeats: int, workloads: int) -> list[float]:
    """Time `perceive` in this process, with optional sibling CPU hogs."""
    import multiprocessing as mp

    from autonomy.perception import perceive, warmup

    warmup(intensity)
    ctx = mp.get_context("spawn")
    stop = ctx.Event()
    procs = start_workloads(ctx, stop, workloads) if workloads else []
    samples: list[float] = []
    # One call can finish inside a single timeslice. A burst is long enough
    # that the scheduler has to share the core with the background processes.
    burst = 6
    try:
        if procs:
            time.sleep(0.2)
        perceive(0.0, 16.67, 32.0, 16.67, 0.0, 1, intensity=intensity, min_duration_s=0.0)
        for index in range(repeats):
            started = time.perf_counter()
            for offset in range(burst):
                perceive(
                    0.0,
                    16.67,
                    32.0,
                    16.67,
                    0.0,
                    index * burst + offset + 2,
                    intensity=intensity,
                    min_duration_s=0.0,
                )
            samples.append((time.perf_counter() - started) / burst)
    finally:
        stop.set()
        stop_workloads(procs)
    return samples
