"""Evidence tools. Plain functions over a capsule.

These are the same operations the future Lambda / ECS Fargate tools will run
(time alignment, manifest diff, pre-contact slice, braking metrics). The agent
calls them through the MCP-style schemas in `TOOL_SCHEMAS`. Nothing here
injects latency. Differences come from the recorded local and SIL traces.
"""

from __future__ import annotations

import csv
import io
import statistics
from typing import Any

from handoff.models import Capsule, Tick

# The printed "strongest braking" in fidelity/cli.py is the max 0.25 s speed
# drop over the whole trace, so a single impact sample can dominate it.
# Sustained pre-impact deceleration uses only windows that end before contact.
BRAKE_WINDOW_S = 0.25
ONSET_DROP_MPS = 0.15
ALIGN_TOLERANCE_S = 0.02
HIDDEN_S = 0.15  # shorter gaps are one missed lidar frame

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "diff_manifest",
        "description": "List vehicle, sensor, and realism settings that differ between the paired local and SIL runs.",
        "inputSchema": {
            "type": "object",
            "properties": {"capsule_key": {"type": "string"}},
            "required": ["capsule_key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_results",
        "description": "Collision, contact time, minimum gap, brake-request time, and first-seen times for both modes.",
        "inputSchema": {
            "type": "object",
            "properties": {"capsule_key": {"type": "string"}},
            "required": ["capsule_key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "align_timeseries",
        "description": "Align the local and SIL traces on time and report where speed and gap diverge.",
        "inputSchema": {
            "type": "object",
            "properties": {"capsule_key": {"type": "string"}},
            "required": ["capsule_key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "braking_metrics",
        "description": (
            "First detection, since when each car was in view without a break, brake-request time, brake onset, sustained pre-impact deceleration, "
            "and peak deceleration including the contact sample. The peak can include the impact spike; "
            "the sustained value cannot."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"capsule_key": {"type": "string"}},
            "required": ["capsule_key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "slice_pre_contact",
        "description": "Summarise the window immediately before contact (or the end of a passing run).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "capsule_key": {"type": "string"},
                "before_s": {"type": "number", "description": "Seconds of trace to keep before contact. Default 2."},
            },
            "required": ["capsule_key"],
            "additionalProperties": False,
        },
    },
]


def _q(value: float | None, digits: int = 3) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _nearest(ticks: list[Tick], t: float) -> Tick | None:
    if not ticks:
        return None
    best = min(ticks, key=lambda tick: abs(tick.t - t))
    if abs(best.t - t) <= ALIGN_TOLERANCE_S:
        return best
    return None


def _min_gap(tick: Tick) -> float | None:
    if not tick.cars:
        return None
    return min(car.gap for car in tick.cars.values())


def diff_manifest(capsule: Capsule) -> dict[str, Any]:
    changes: list[dict[str, Any]] = []
    local_vehicle = capsule.manifest.vehicle.model_dump()
    # One vehicle description is shared. Surface it so a reviewer can see it was compared.
    for field, value in local_vehicle.items():
        changes.append({"field": f"vehicle.{field}", "local": value, "sil": value, "same": True})
    local_r = capsule.manifest.realism["local"].model_dump()
    sil_r = capsule.manifest.realism["sil"].model_dump()
    for field in sorted(set(local_r) | set(sil_r)):
        if field == "name":
            continue
        lv, sv = local_r.get(field), sil_r.get(field)
        if lv != sv:
            changes.append({"field": f"realism.{field}", "local": lv, "sil": sv, "same": False})
    local_s = capsule.manifest.sensor["local"].model_dump()
    sil_s = capsule.manifest.sensor["sil"].model_dump()
    for field in sorted(set(local_s) | set(sil_s)):
        lv, sv = local_s.get(field), sil_s.get(field)
        if lv != sv:
            changes.append({"field": f"sensor.{field}", "local": lv, "sil": sv, "same": False})
    differing = [row for row in changes if not row["same"]]
    return {"changes": changes, "differing_fields": [row["field"] for row in differing]}


def read_results(capsule: Capsule) -> dict[str, Any]:
    def side(mode: str) -> dict[str, Any]:
        row = getattr(capsule.result, mode)
        return row.model_dump()

    return {"local": side("local"), "sil": side("sil")}


def align_timeseries(capsule: Capsule) -> dict[str, Any]:
    pairs: list[tuple[Tick, Tick]] = []
    for tick in capsule.local_ticks:
        other = _nearest(capsule.sil_ticks, tick.t)
        if other is not None:
            pairs.append((tick, other))
    max_speed = 0.0
    t_at = None
    gap_hits: list[dict[str, Any]] = []
    seen_gap: set[str] = set()
    for local, sil in pairs:
        delta = abs(sil.ego_speed - local.ego_speed)
        if delta >= max_speed:
            max_speed = delta
            t_at = local.t
        names = set(local.cars) & set(sil.cars)
        for name in sorted(names):
            gap_delta = abs(sil.cars[name].gap - local.cars[name].gap)
            if gap_delta > 0.5 and name not in seen_gap:
                seen_gap.add(name)
                gap_hits.append({"object": name, "t": _q(local.t), "abs_gap_delta_m": _q(gap_delta)})
    return {
        "aligned_rows": len(pairs),
        "max_abs_speed_delta_mps": _q(max_speed),
        "t_at_max_speed_delta": _q(t_at),
        "gap_divergence": gap_hits,
    }


def _windows(ticks: list[Tick], *, start_at: float | None, end_before: float | None) -> list[float]:
    times = [tick.t for tick in ticks]
    speeds = [tick.ego_speed for tick in ticks]
    out: list[float] = []
    end_index = 0
    for start_index, t0 in enumerate(times):
        if start_at is not None and t0 + 1e-9 < start_at:
            continue
        while end_index < len(times) and times[end_index] < t0 + BRAKE_WINDOW_S - 1e-6:
            end_index += 1
        if end_index >= len(times):
            break
        t1 = times[end_index]
        if end_before is not None and t1 >= end_before - 1e-9:
            break
        dt = t1 - t0
        if dt <= 0:
            continue
        out.append((speeds[start_index] - speeds[end_index]) / dt)
    return out


def _onset(ticks: list[Tick], request_s: float | None, contact_s: float | None) -> float | None:
    if request_s is None or not ticks:
        return None
    start = min(range(len(ticks)), key=lambda i: abs(ticks[i].t - request_s))
    baseline = ticks[start].ego_speed
    for tick in ticks[start:]:
        if contact_s is not None and tick.t >= contact_s - 1e-9:
            break
        if baseline - tick.ego_speed >= ONSET_DROP_MPS:
            return tick.t
    return None


def _first_detection(ticks: list[Tick]) -> dict[str, float]:
    found: dict[str, float] = {}
    for tick in ticks:
        for name in tick.visible:
            found.setdefault(name, tick.t)
    return {name: round(t, 4) for name, t in found.items()}


def _seen_since(ticks: list[Tick], request_s: float | None) -> dict[str, float]:
    """Since when each car was in view without a break, up to the brake request.

    A car can be seen early, then hidden for seconds. Its first detection says nothing about that.
    """
    since: dict[str, float] = {}
    last: dict[str, float] = {}
    for tick in ticks:
        if request_s is not None and tick.t > request_s + 1e-9:
            break
        for name in tick.visible:
            if name not in last or tick.t - last[name] > HIDDEN_S:
                since[name] = round(tick.t, 4)
            last[name] = tick.t
    return since


def _requested_decel(ticks: list[Tick]) -> float | None:
    asked = [-tick.request for tick in ticks if tick.request < 0]
    if not asked:
        return None
    return round(max(asked), 4)


def _side_braking(capsule: Capsule, mode: str) -> dict[str, Any]:
    ticks = capsule.ticks(mode)
    result = getattr(capsule.result, mode)
    contact = result.contact_s
    request_s = result.brake_request_s
    pre = _windows(ticks, start_at=request_s, end_before=contact)
    whole = _windows(ticks, start_at=request_s, end_before=None)
    return {
        "brake_request_s": request_s,
        "brake_onset_s": _q(_onset(ticks, request_s, contact)),
        "sustained_pre_impact_mps2": _q(statistics.median(pre)) if pre else None,
        "peak_including_contact_mps2": _q(max(whole)) if whole else None,
        "pre_impact_windows": len(pre),
        "requested_decel_mps2": _requested_decel(ticks),
    }


def braking_metrics(capsule: Capsule) -> dict[str, Any]:
    return {
        "local": _side_braking(capsule, "local"),
        "sil": _side_braking(capsule, "sil"),
        "first_detection_s": {
            "local": _first_detection(capsule.local_ticks),
            "sil": _first_detection(capsule.sil_ticks),
        },
        "in_view_since_s": {
            "local": _seen_since(capsule.local_ticks, capsule.result.local.brake_request_s),
            "sil": _seen_since(capsule.sil_ticks, capsule.result.sil.brake_request_s),
        },
        "window_s": BRAKE_WINDOW_S,
        "note": (
            "sustained_pre_impact_mps2 is the median 0.25 s deceleration of windows that "
            "end before contact. peak_including_contact_mps2 can include the impact sample."
        ),
    }


def _slice_side(ticks: list[Tick], contact_s: float | None, before_s: float) -> dict[str, Any]:
    if not ticks:
        return {"rows": 0}
    end = contact_s if contact_s is not None else ticks[-1].t
    start = end - before_s
    chosen = [tick for tick in ticks if start - 1e-9 <= tick.t < (end - 1e-9 if contact_s is not None else end + 1e-9)]
    if contact_s is None:
        chosen = [tick for tick in ticks if tick.t >= start - 1e-9]
    preview = []
    if chosen:
        step = max(1, len(chosen) // 8)
        for tick in chosen[::step][:8]:
            preview.append({
                "t": _q(tick.t),
                "ego_speed": _q(tick.ego_speed),
                "request": _q(tick.request),
                "min_gap_m": _q(_min_gap(tick)),
                "visible": list(tick.visible),
            })
    gaps = [g for g in (_min_gap(tick) for tick in chosen) if g is not None]
    return {
        "t_start": _q(chosen[0].t) if chosen else None,
        "t_end": _q(chosen[-1].t) if chosen else None,
        "contact_s": contact_s,
        "rows": len(chosen),
        "speed_start": _q(chosen[0].ego_speed) if chosen else None,
        "speed_end": _q(chosen[-1].ego_speed) if chosen else None,
        "min_gap_m": _q(min(gaps)) if gaps else None,
        "preview": preview,
    }


def slice_pre_contact(capsule: Capsule, before_s: float = 2.0) -> dict[str, Any]:
    return {
        "before_s": before_s,
        "local": _slice_side(capsule.local_ticks, capsule.result.local.contact_s, before_s),
        "sil": _slice_side(capsule.sil_ticks, capsule.result.sil.contact_s, before_s),
    }


FUNCTIONS = {
    "diff_manifest": lambda capsule, args: diff_manifest(capsule),
    "read_results": lambda capsule, args: read_results(capsule),
    "align_timeseries": lambda capsule, args: align_timeseries(capsule),
    "braking_metrics": lambda capsule, args: braking_metrics(capsule),
    "slice_pre_contact": lambda capsule, args: slice_pre_contact(capsule, float(args.get("before_s", 2.0))),
}


def car_columns(ticks: list[Tick]) -> list[str]:
    names: set[str] = set()
    for tick in ticks:
        names.update(tick.cars)
    columns = ["t", "ego_speed", "request", "visible", "sensor_frame"]
    for name in sorted(names):
        columns.extend([f"{name}_gap", f"{name}_lateral", f"{name}_speed"])
    return columns


def ticks_to_rows(ticks: list[Tick]) -> tuple[list[str], list[dict[str, Any]]]:
    columns = car_columns(ticks)
    rows = []
    for tick in ticks:
        row: dict[str, Any] = {
            "t": tick.t,
            "ego_speed": tick.ego_speed,
            "request": tick.request,
            "visible": "|".join(tick.visible),
            "sensor_frame": int(bool(tick.sensor_frame)),
        }
        for name, car in tick.cars.items():
            row[f"{name}_gap"] = car.gap
            row[f"{name}_lateral"] = car.lateral
            row[f"{name}_speed"] = car.speed
        for column in columns:
            row.setdefault(column, "" if column == "visible" else None)
        rows.append(row)
    return columns, rows


def ticks_to_csv(ticks: list[Tick]) -> str:
    columns, rows = ticks_to_rows(ticks)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def csv_to_ticks(text: str) -> list[Tick]:
    reader = csv.DictReader(io.StringIO(text))
    names = sorted({header[: -len("_gap")] for header in (reader.fieldnames or []) if header.endswith("_gap")})
    ticks: list[Tick] = []
    for row in reader:
        cars = {}
        for name in names:
            gap = row.get(f"{name}_gap") or ""
            if gap == "":
                continue
            cars[name] = {"gap": float(gap), "lateral": float(row[f"{name}_lateral"]), "speed": float(row[f"{name}_speed"])}
        visible = [part for part in (row.get("visible") or "").split("|") if part]
        ticks.append(Tick(
            t=float(row["t"]),
            ego_speed=float(row["ego_speed"]),
            request=float(row["request"]),
            visible=visible,
            sensor_frame=row.get("sensor_frame") in {"1", "true", "True"},
            cars=cars,
        ))
    return ticks


def ticks_to_parquet(ticks: list[Tick]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    columns, rows = ticks_to_rows(ticks)
    table = pa.Table.from_pylist(rows, schema=_parquet_schema(columns))
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    return buffer.getvalue()


def _parquet_schema(columns: list[str]):
    import pyarrow as pa

    fields = []
    for name in columns:
        if name in {"visible"}:
            fields.append((name, pa.string()))
        elif name == "sensor_frame":
            fields.append((name, pa.int8()))
        else:
            fields.append((name, pa.float64()))
    return pa.schema(fields)
