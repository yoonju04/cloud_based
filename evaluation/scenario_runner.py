"""Run the cut-in once: a world, a workload (or a capsule timeline), a consumption policy.

    py -m evaluation.scenario_runner --workload local                 # 개발자 노트북: PASS
    py -m evaluation.scenario_runner --workload cloud_contention      # 클라우드 대역: FAIL
    py -m evaluation.scenario_runner --timeline capsule\\execution_timeline.json   # 캡슐 맥락 재생
    ... --play                                                       # esmini 창으로

Each esmini run happens in its own process when called through
`run_isolated`, so the esmini DLL starts clean every time.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from evaluation.failure_oracle import assess
from evaluation.workload_generator import WORKLOADS
from runtime.scheduler import run as run_runtime

DURATION_S = 14.0
REPO = Path(__file__).resolve().parents[1]


def make_world(simulator: str, home=None, viewer: bool = False):
    if simulator == "esmini":
        from adapters.esmini_adapter import EsminiWorld

        return EsminiWorld(home, viewer=viewer)
    from adapters.kinematic_adapter import KinematicWorld

    return KinematicWorld()


def run(*, simulator: str = "esmini", workload: str = "local", timeline: dict | None = None,
        consumption: str | None = None, staleness_guard: bool = False, seed: int = 4821,
        home=None, viewer: bool = False, clamp: dict | None = None) -> dict:
    if timeline is not None:
        from adapters.replay_adapter import ReplayWorkload

        load = ReplayWorkload(timeline, clamp)
        consumption = consumption or ("relative" if clamp else "recorded")
    else:
        load = WORKLOADS[workload](seed=seed)
        consumption = consumption or "runtime"
    world = make_world(simulator, home, viewer)
    try:
        rec = run_runtime(world, load, duration=DURATION_S, consumption=consumption, staleness_guard=staleness_guard,
                          on_step=lambda _t: not world.quit_requested())
        assertion = assess(rec.truth)
        if viewer:
            world.hold(3.0)
    finally:
        world.close()
    return {
        "meta": {"simulator": getattr(world, "simulator", simulator), "workload": load.name, "consumption": consumption,
                 "staleness_guard": staleness_guard, "seed": seed, "duration_s": DURATION_S},
        "assertion": assertion,
        "perception": rec.rows("perception"),
        "planning": rec.rows("planning"),
        "truth": rec.truth,
    }


def run_isolated(**kwargs) -> dict:
    """Same as run(), in a child process (esmini DLL state stays out of the API process)."""
    with tempfile.TemporaryDirectory(prefix="sil_run_") as tmp:
        out = Path(tmp) / "run.json"
        cmd = [sys.executable, "-m", "evaluation.scenario_runner", "--json", str(out),
               "--simulator", kwargs.get("simulator", "esmini"), "--workload", kwargs.get("workload", "local"),
               "--seed", str(kwargs.get("seed", 4821))]
        if kwargs.get("home"):
            cmd += ["--esmini", str(kwargs["home"])]
        if kwargs.get("timeline") is not None:
            path = Path(tmp) / "timeline.json"
            path.write_text(json.dumps(kwargs["timeline"]), encoding="utf-8")
            cmd += ["--timeline", str(path)]
        if kwargs.get("consumption"):
            cmd += ["--consumption", kwargs["consumption"]]
        if kwargs.get("staleness_guard"):
            cmd += ["--staleness-guard"]
        if kwargs.get("clamp"):
            cmd += ["--clamp", json.dumps(kwargs["clamp"])]
        subprocess.run(cmd, check=True, cwd=str(REPO), timeout=300, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return json.loads(out.read_text(encoding="utf-8"))


def open_viewer(**kwargs) -> int:
    cmd = [sys.executable, "-m", "evaluation.scenario_runner", "--play", "--workload", kwargs.get("workload", "local")]
    if kwargs.get("home"):
        cmd += ["--esmini", str(kwargs["home"])]
    if kwargs.get("timeline_path"):
        cmd += ["--timeline", str(kwargs["timeline_path"])]
    if kwargs.get("consumption"):
        cmd += ["--consumption", kwargs["consumption"]]
    if kwargs.get("staleness_guard"):
        cmd += ["--staleness-guard"]
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(cmd, cwd=str(REPO), creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc.pid


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--simulator", choices=("esmini", "kinematic"), default="esmini")
    parser.add_argument("--workload", choices=sorted(WORKLOADS), default="local")
    parser.add_argument("--timeline", type=Path, default=None, help="capsule execution_timeline.json (replay)")
    parser.add_argument("--consumption", choices=("runtime", "recorded", "latest", "relative"), default=None)
    parser.add_argument("--clamp", default=None, help="JSON: replay timing clamped to a budget")
    parser.add_argument("--staleness-guard", action="store_true")
    parser.add_argument("--seed", type=int, default=4821)
    parser.add_argument("--esmini", default=None)
    parser.add_argument("--play", action="store_true")
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    timeline = json.loads(args.timeline.read_text(encoding="utf-8")) if args.timeline else None
    out = run(simulator=args.simulator, workload=args.workload, timeline=timeline, consumption=args.consumption,
              staleness_guard=args.staleness_guard, seed=args.seed, home=args.esmini, viewer=args.play,
              clamp=json.loads(args.clamp) if args.clamp else None)
    if args.json:
        args.json.write_text(json.dumps(out), encoding="utf-8")
    a = out["assertion"]
    print(f"{out['meta']['simulator']} · {out['meta']['workload']} · consume={out['meta']['consumption']} → "
          f"{a['verdict']}" + (f" t={a['failure_time_s']}s" if a["failure_time_s"] else f" (min gap {a['min_gap_m']} m)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
