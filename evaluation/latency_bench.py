"""Measure module latency on this machine: same commit, same scenario, N runs.

    py -m evaluation.latency_bench --label laptop --runs 5
    py -m evaluation.latency_bench --label laptop+stress --runs 5 --stress 20
    py -m evaluation.latency_bench --label cloud --simulator carla ...   (CARLA node, see adapters/carla_adapter.py)

Writes var/latency/<label>.json with every record, then prints the
p50/p95/p99/max table. Compare files with `py -m our_product.latency_report`.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from evaluation.failure_oracle import assess
from runtime.process_runtime import run_measured

REPO = Path(__file__).resolve().parents[1]
OUT_DIR = REPO / "var" / "latency"
DURATION_S = 14.0


def make_world(simulator: str, home=None):
    if simulator == "esmini":
        from adapters.esmini_adapter import EsminiWorld

        return EsminiWorld(home)
    if simulator == "carla":
        from adapters.carla_adapter import CarlaWorld

        return CarlaWorld()
    from adapters.kinematic_adapter import KinematicWorld

    return KinematicWorld()


def host_info() -> dict:
    return {"platform": platform.platform(), "machine": platform.machine(), "processor": platform.processor(),
            "cpus": os.cpu_count(), "python": sys.version.split()[0], "node": "local" if not os.getenv("CLOUD_NODE") else os.getenv("CLOUD_NODE")}


def bench(*, label: str, runs: int, simulator: str, stress: int, perception_load_ms: float, home=None) -> dict:
    out = {"label": label, "measured": True, "host": host_info(), "recorded_at": datetime.now(timezone.utc).isoformat(),
           "setup": {"simulator": simulator, "stress_processes": stress, "perception_load_ms": perception_load_ms,
                     "duration_s": DURATION_S, "processes": ["world+control (main)", "perception", "planning"]},
           "runs": []}
    for i in range(runs):
        world = make_world(simulator, home)
        try:
            run = run_measured(world, duration=DURATION_S, perception_load_ms=perception_load_ms, stress=stress)
        finally:
            world.close()
        run["assertion"] = assess(run["truth"])
        run["truth"] = run["truth"][::10]  # keep the file small; latency comes from module records
        out["runs"].append(run)
        print(f"run {i + 1}/{runs}: {run['assertion']['verdict']}", flush=True)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--label", required=True)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--simulator", choices=("kinematic", "esmini", "carla"), default="esmini")
    parser.add_argument("--esmini", default=None)
    parser.add_argument("--stress", type=int, default=0, help="CPU를 바쁘게 하는 프로세스 수")
    parser.add_argument("--perception-load-ms", type=float, default=0.0, help="Perception 계산 부하 (ms, 실제 인지 알고리즘 대역)")
    args = parser.parse_args(argv)
    data = bench(label=args.label, runs=args.runs, simulator=args.simulator, stress=args.stress,
                 perception_load_ms=args.perception_load_ms, home=args.esmini)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{args.label.replace('/', '_')}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    from our_product.latency_report import compare, summarise

    print(compare([summarise(data)]))
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
