"""How a run is judged: the one evaluation the server and the local esmini package share.

The verdict, the contact time and the minimum gap come from fidelity.run.run itself (the same
runner the server uses). This module adds what is read off the recorded ticks the same way
everywhere: the minimum time-to-collision (TTC) and the PASS rule (a PASS that braked before
anything happened is luck, not a pass). Standard library only: the local package copies this
file as sil_eval.py, so the developer's PC prints exactly what the server would.
"""

from __future__ import annotations

IN_PATH_LATERAL_M = 1.8  # a car whose centre is within this of the ego's centre is in the ego's way (car width 1.8 m)
CLOSING_MIN_MPS = 0.01


def in_path(car: dict) -> bool:
    return abs(float(car.get("lateral", 99.0))) < IN_PATH_LATERAL_M and float(car.get("gap", -1.0)) > -5.0


def ttc_of(tick: dict) -> tuple[float, str] | None:
    """Smallest TTC over the cars in the ego's way at one tick: gap / (ego speed - car speed) while closing."""
    best = None
    for name, car in (tick.get("cars") or {}).items():
        if not in_path(car):
            continue
        closing = float(tick.get("ego_speed", 0.0)) - float(car.get("speed", 0.0))
        if closing <= CLOSING_MIN_MPS:
            continue
        ttc = max(0.0, float(car["gap"])) / closing
        if best is None or ttc < best[0]:
            best = (ttc, name)
    return best


def min_ttc(ticks: list[dict]) -> dict:
    """{"s", "t", "row", "car"} of the smallest TTC in the run (row = index in ticks), or Nones."""
    out = {"s": None, "t": None, "row": None, "car": None}
    for row, tick in enumerate(ticks):
        found = ttc_of(tick)
        if found is not None and (out["s"] is None or found[0] < out["s"]):
            out = {"s": round(found[0], 3), "t": tick.get("t"), "row": row, "car": found[1]}
    return out


def passed(result: dict) -> bool:
    return result.get("verdict") == "PASS" and not result.get("phantom_brake")


def evaluate(result: dict) -> dict:
    """The KPI of one run (a fidelity Result.to_dict(), or a stored record with ticks)."""
    ticks = result.get("ticks") or []
    ttc = min_ttc(ticks)
    return {
        "verdict": "PASS" if passed(result) else "FAIL",
        "raw_verdict": result.get("verdict"),
        "collision": result.get("verdict") == "FAIL",
        "contact_s": result.get("contact_s"),
        "contact_speed_mps": result.get("contact_speed_mps"),
        "min_gap_m": result.get("min_gap_m"),
        "min_ttc_s": ttc["s"],
        "min_ttc_at_s": ttc["t"],
        "min_ttc_row": ttc["row"],
        "brake_request_s": result.get("brake_request_s"),
        "phantom_brake": bool(result.get("phantom_brake")),
        "simulator": result.get("simulator", ""),
        "ticks": len(ticks),
    }


def line(level: str, kpi: dict) -> str:
    """One printed line, the same on the server log and on the developer's PC."""
    gap = "-" if kpi["min_gap_m"] is None else f"{kpi['min_gap_m']:.3f} m"
    ttc = "-" if kpi["min_ttc_s"] is None else f"{kpi['min_ttc_s']:.2f} s"
    hit = f", contact {kpi['contact_s']:.3f} s at {kpi['contact_speed_mps']} m/s" if kpi["collision"] else ""
    brake = "-" if kpi["brake_request_s"] is None else f"{kpi['brake_request_s']:.3f} s"
    return f"[{level}] {kpi['verdict']}  min gap {gap}  min TTC {ttc}  brake request {brake}{hit}" + ("  (phantom brake)" if kpi["phantom_brake"] else "")
