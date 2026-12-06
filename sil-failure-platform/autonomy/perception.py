"""Perception: ego/lead kinematics to gap and relative velocity.

The numeric result is the geometric gap. A load-sensitive matrix path sits on
that result so the execution time grows when other processes contend for CPU,
without changing the published distance. `min_duration_s` keeps doing CPU work
until a floor is met. That floor is the deterministic overrun used when a
machine cannot produce a collision from contention alone.
"""

from __future__ import annotations

import math
import os
import time

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

import numpy as np

from autonomy.interfaces import ObjectState

# Deadline used by the scheduler and the analyzer. One world tick.
PERIOD_S = 0.025


def perceive(
    ego_x: float,
    ego_v: float,
    lead_x: float,
    lead_v: float,
    timestamp_s: float,
    sequence_id: int,
    *,
    intensity: str = "light",
    min_duration_s: float = 0.0,
) -> ObjectState:
    """Estimate gap and relative velocity. Wall time depends on `intensity`."""
    distance = float(lead_x - ego_x)
    relative_velocity = float(lead_v - ego_v)
    residual = _load_sensitive_refine(distance, relative_velocity, intensity)
    if min_duration_s > 0.0:
        residual += _busy_for(min_duration_s)
    # Residual is computed so the work cannot be deleted. It does not move the measurement.
    distance = distance + 0.0 * residual
    relative_velocity = relative_velocity + 0.0 * residual
    return ObjectState(
        timestamp=float(timestamp_s),
        sequence_id=int(sequence_id),
        distance=float(distance),
        relative_velocity=float(relative_velocity),
    )


def _load_sensitive_refine(distance: float, relative_velocity: float, intensity: str) -> float:
    if intensity == "heavy":
        # About 12 ms on one core. With equal-priority background processes
        # the same kernel misses the 25 ms deadline. The distance result is
        # unchanged; only the runtime moves.
        size, iters = 256, 28
    elif intensity == "light":
        size, iters = 32, 3
    else:
        raise ValueError(f"unknown perception intensity: {intensity}")
    rng = np.random.default_rng(0)
    matrix_a = rng.random((size, size))
    matrix_b = rng.random((size, size))
    for _ in range(iters):
        matrix_a = matrix_a @ matrix_b
        scale = float(np.max(np.abs(matrix_a))) + 1e-9
        matrix_a = matrix_a / scale
    anchor = float(matrix_a[0, 0]) + 1e-12 * distance + 1e-12 * relative_velocity
    return anchor


def _busy_for(duration_s: float) -> float:
    """Burn CPU until `duration_s` has elapsed on the perf counter."""
    deadline = time.perf_counter() + duration_s
    acc = 0.2
    while time.perf_counter() < deadline:
        acc = math.fmod(acc * 1.0000023 + 0.000013, 1.0)
    return acc


def warmup(intensity: str = "light") -> None:
    """Pay the first BLAS touch inside the perception process, before the loop."""
    perceive(0.0, 0.0, 1.0, 0.0, 0.0, 0, intensity=intensity, min_duration_s=0.0)
