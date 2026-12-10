"""Latency distributions from measured runs, and the local vs cloud comparison.

    py -m our_product.latency_report var\\latency\\laptop.json var\\latency\\laptop_stress.json [cloud.json]

Every metric is computed from telemetry records, so a file recorded on the
CARLA cloud node with the same recorder drops straight in.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from our_product.timing_budget import DEFAULT_BUDGET

METRICS = [
    ("perception_latency_ms", "Perception 지연 (센서 샘플 → Planning 도착)", "perception_latency_ms"),
    ("perception_compute_ms", "Perception 계산 시간", None),
    ("transport_ms", "메시지 전달 (발행 → 수신)", None),
    ("planning_start_jitter_ms", "Planning 시작 지연 (예정 → 실제)", "planning_start_jitter_ms"),
    ("planning_execution_ms", "Planning 실행 시간", "planning_execution_ms"),
    ("consumed_input_age_ms", "Planning이 쓴 입력의 나이", "planning_input_age_ms"),
    ("command_latency_ms", "명령 전달 (Planning 끝 → Control 적용)", None),
]


def samples(run: dict, warmup_s: float = 0.5) -> dict[str, list[float]]:
    out = {key: [] for key, _, _ in METRICS}
    for r in run["perception"]:
        if r["scheduled_time"] < warmup_s:
            continue
        sample = r["input_payload"].get("sample_wall", r["scheduled_time"])
        out["perception_compute_ms"].append((r["execution_end"] - r["execution_start"]) * 1000)
        if r.get("receive_time") is not None:
            out["perception_latency_ms"].append((r["receive_time"] - sample) * 1000)
            out["transport_ms"].append((r["receive_time"] - r["publish_time"]) * 1000)
    for r in run["planning"]:
        if r["scheduled_time"] < warmup_s:
            continue
        out["planning_start_jitter_ms"].append((r["execution_start"] - r["scheduled_time"]) * 1000)
        out["planning_execution_ms"].append((r["execution_end"] - r["execution_start"]) * 1000)
        if r["state_snapshot"].get("data_age_ms") is not None:
            out["consumed_input_age_ms"].append(r["state_snapshot"]["data_age_ms"])
    for c in run.get("commands", []):
        out["command_latency_ms"].append((c["applied"] - c["planning_end"]) * 1000)
    return out


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def summarise(bench: dict) -> dict:
    pooled = {key: [] for key, _, _ in METRICS}
    for run in bench["runs"]:
        for key, values in samples(run).items():
            pooled[key].extend(values)
    budget = DEFAULT_BUDGET.__dict__
    rows = []
    for key, label, budget_key in METRICS:
        v = pooled[key]
        row = {"key": key, "label": label, "n": len(v),
               "p50": percentile(v, 0.5), "p95": percentile(v, 0.95), "p99": percentile(v, 0.99), "max": max(v) if v else None,
               "budget": budget.get(budget_key) if budget_key else None}
        row["within_budget"] = None if row["budget"] is None or row["max"] is None else row["max"] <= row["budget"]
        rows.append({k: (round(x, 3) if isinstance(x, float) else x) for k, x in row.items()})
    verdicts = [r["assertion"]["verdict"] for r in bench["runs"]]
    return {"label": bench["label"], "host": bench.get("host"), "setup": bench.get("setup"), "runs": len(bench["runs"]),
            "verdicts": {v: verdicts.count(v) for v in set(verdicts)}, "metrics": rows,
            "budget_source": DEFAULT_BUDGET.source, "measured": bench.get("measured", True)}


def compare(summaries: list[dict]) -> str:
    """Markdown table: one row per metric, p50 / p99 / max per environment."""
    head = "| 지표 | " + " | ".join(f"{s['label']} p50 / p99 / max" for s in summaries) + " | ECU 예산 |"
    sep = "|---|" + "---|" * len(summaries) + "---|"
    lines = [head, sep]
    for i, (key, label, _) in enumerate(METRICS):
        cells = []
        for s in summaries:
            m = s["metrics"][i]
            cells.append("—" if m["p50"] is None else f"{m['p50']:.2f} / {m['p99']:.2f} / {m['max']:.2f}")
        budget = summaries[0]["metrics"][i]["budget"]
        lines.append(f"| {label} | " + " | ".join(cells) + f" | {'' if budget is None else f'{budget:.0f}'} |")
    lines.append("")
    lines.append("판정: " + "; ".join(f"{s['label']} {s['verdicts']} ({s['runs']}회)" for s in summaries))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--md", type=Path, default=None)
    args = parser.parse_args(argv)
    summaries = [summarise(json.loads(f.read_text(encoding="utf-8"))) for f in args.files]
    table = compare(summaries)
    print(table)
    if args.md:
        args.md.write_text(table + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
