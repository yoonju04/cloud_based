"""What the local package learns from a CARLA run. Plain Python, deterministic, no random search.

curve_evasive  fit_lateral: a dynamic bicycle (handoff.xsim.common.DynamicEgo) whose cornering stiffness, steering gain
               and grip are fitted to the recorded CARLA trajectory (multiple shooting: from every 0.5 s of the CARLA
               run, start the model in the recorded state, feed it the recorded wheel angle and speed for 2 s, compare
               lateral position and yaw rate). Mass, inertia, axle positions and the steering limit come from CARLA's
               own vehicle physics control; grip starts at the 0.8 g the tyres were set to.
sensor_race    fit_brake: dead time, build-up lag and the deceleration limit of CARLA's brake, from the recorded speed
               after the brake request. The sensor timing is not fitted: it is replayed as recorded (sensor_lags).
"""

from __future__ import annotations

import math

from handoff.xsim.common import DT_S, DynamicEgo, Longitudinal, Road, Vehicle


def _windows(ticks: list[dict], length: int = 20, every: int = 10) -> list[int]:
    return list(range(0, max(1, len(ticks) - length), every))


def lateral_cost(v: Vehicle, road: Road, ticks: list[dict], length: int = 40) -> float:
    total, n = 0.0, 0
    for start in _windows(ticks, length):
        t0 = ticks[start]
        ego = DynamicEgo(road, t0["s"], t0["e_y"], t0["ego_speed"], v, None, DT_S)
        ego.e_psi, ego.vy, ego.r = t0["e_psi"], t0.get("vy", 0.0), t0["yaw_rate"]
        for k in range(start, min(start + length, len(ticks) - 1)):
            ego.step(ticks[k]["steer_applied"], 0.0)
            ego.vx = ticks[k + 1]["ego_speed"]  # speed as recorded: the fit is about the lateral response
            nxt = ticks[k + 1]
            total += (ego.e_y - nxt["e_y"]) ** 2 + 0.5 * (ego.r - nxt["yaw_rate"]) ** 2
            n += 1
            if not math.isfinite(ego.e_y) or abs(ego.e_y) > 50:
                return 1e9
    return total / max(n, 1)


def fit_lateral(run: dict, road: Road) -> tuple[Vehicle, dict]:
    ticks = [t for t in run["ticks"] if "steer_applied" in t]
    contact = run.get("contact_s")
    if contact is not None:
        ticks = [t for t in ticks if t["t"] < contact - 0.15]  # after contact the collision, not the tyres, moves the car
    v = Vehicle.from_dict(run["xsim"]["vehicle"])
    names = {"c_front": (5e3, 4e5), "c_rear": (5e3, 6e5), "steer_gain": (0.3, 1.5), "mu": (0.3, 1.3)}
    best = lateral_cost(v, road, ticks)
    start = best
    history = [round(best, 5)]
    for factor in (1.6, 1.25, 1.1, 1.04):
        for _ in range(4):
            improved = False
            for name, (lo, hi) in names.items():
                for f in (factor, 1 / factor):
                    trial = Vehicle.from_dict(v.to_dict())
                    setattr(trial, name, min(hi, max(lo, getattr(v, name) * f)))
                    cost = lateral_cost(trial, road, ticks)
                    if cost < best - 1e-9:
                        v, best, improved = trial, cost, True
            history.append(round(best, 5))
            if not improved:
                break
    v.source = {**v.source, "fit": "multiple shooting on the CARLA run (2 s windows every 0.5 s): e_y and yaw rate",
                "fit_rms_before": round(math.sqrt(start), 4), "fit_rms_after": round(math.sqrt(best), 4), "fit_ticks": len(ticks),
                "fitted": ["c_front", "c_rear", "steer_gain", "mu"], "from_carla": ["mass", "iz", "a", "b", "max_steer_rad", "length", "width"]}
    return v, {"rms_before": round(math.sqrt(start), 4), "rms_after": round(math.sqrt(best), 4), "history": history}


def brake_cost(v: Vehicle, ticks: list[dict], i0: int) -> float:
    lon = Longitudinal(v, DT_S)
    speed, s, total = ticks[i0]["ego_speed"], ticks[i0]["s"], 0.0
    for k in range(i0, len(ticks) - 1):
        a = lon.step(ticks[k]["request"])
        new = max(0.0, speed + a * DT_S)
        s += 0.5 * (speed + new) * DT_S
        speed = new
        nxt = ticks[k + 1]
        total += (s - nxt["s"]) ** 2 + 0.2 * (speed - nxt["ego_speed"]) ** 2
    return total / max(1, len(ticks) - 1 - i0)


def fit_brake(run: dict) -> tuple[Vehicle, dict]:
    ticks = run["ticks"]
    contact = run.get("contact_s")
    if contact is not None:
        ticks = [t for t in ticks if t["t"] < contact - 0.05]
    i0 = next((i for i, t in enumerate(ticks) if t["request"] < -0.5), None)
    if i0 is None or len(ticks) - i0 < 6:
        raise ValueError("CARLA 기록에 제동 구간이 없어요")
    best = None
    for dead in [k * DT_S for k in range(0, 7)]:
        for tau in (0.0, 0.03, 0.06, 0.1, 0.15, 0.2, 0.3, 0.4):
            for dec in [6.0 + 0.1 * k for k in range(0, 41)]:
                v = Vehicle(brake_dead_s=dead, brake_tau_s=tau, max_decel=dec)
                c = brake_cost(v, ticks, i0)
                if best is None or c < best[0]:
                    best = (c, v)
    _, coarse = best
    for tau in [max(0.0, coarse.brake_tau_s + 0.005 * k) for k in range(-8, 9)]:
        for dec in [coarse.max_decel + 0.01 * k for k in range(-15, 16)]:
            v = Vehicle(brake_dead_s=coarse.brake_dead_s, brake_tau_s=tau, max_decel=dec)
            c = brake_cost(v, ticks, i0)
            if c < best[0]:
                best = (c, v)
    cost, v = best
    v.source = {"fit": "grid search on the CARLA run after the brake request: position and speed", "fit_rms_m": round(math.sqrt(cost), 4),
                "ticks": len(ticks) - i0}
    return v, {"rms_m": round(math.sqrt(cost), 4), "dead_s": v.brake_dead_s, "tau_s": round(v.brake_tau_s, 4), "max_decel": round(v.max_decel, 3)}


def capture_race(run: dict) -> dict:
    """What the local package replays from a CARLA sensor_race run: the sensor timing, the motion before braking, the brake."""
    ticks = run["ticks"]
    lon, info = fit_brake(run)
    i_brake = next((i for i, t in enumerate(ticks) if t["request"] < -0.5), len(ticks) - 1)
    t0 = ticks[0]
    return {
        "sensor_lags": run["xsim"].get("sensor_lags") or [t.get("sensor_lag", 0) for t in ticks],
        "track": [[round(t["s"] - t0["s"], 4), t["ego_speed"]] for t in ticks[: i_brake + 4]],
        "gap0_m": t0["cars"]["Stopped"]["gap"],
        "longitudinal": lon.to_dict(), "brake_fit": info,
        "carla": {"verdict": run["verdict"], "contact_s": run["contact_s"], "brake_request_s": run["brake_request_s"],
                  "stale_reads": run["xsim"].get("stale_reads"), "ticks": len(ticks)},
    }
