"""Command line for the SIL failure platform.

    python -m sil_platform.cli demo-e2e
    python -m sil_platform.cli run-local --backend esmini
    python -m sil_platform.cli run-sil --backend carla
"""

from __future__ import annotations

import argparse
import multiprocessing as mp
import sys
from pathlib import Path

from evaluation.failure_oracle import judge
from our_product.replay_engine import replay_closed_loop, replay_open_loop, load_planning_rows
from our_product.verification import verify_with_reference
from sil_platform.pipeline import ARTIFACTS, analyze_bundle, demo_e2e, run_local, run_sil
from telemetry.recorder import load_bundle


def main(argv: list[str] | None = None) -> int:
    mp.freeze_support()
    parser = argparse.ArgumentParser(prog="sil-failure-platform")
    sub = parser.add_subparsers(dest="command", required=True)

    local = sub.add_parser("run-local", help="same algorithms, light perception, no background load")
    _add_backend_args(local)

    sil = sub.add_parser("run-sil", help="same scenario with background CPU workloads")
    _add_backend_args(sil)
    sil.add_argument("--workloads", type=int, default=None, help="background process count (default: from CPU count)")
    sil.add_argument(
        "--min-overrun-ms",
        type=float,
        default=None,
        help="CPU floor for each perception job. Default probes contention and escalates if it cannot fail the scenario.",
    )

    build = sub.add_parser("build-capsule", help="analyze a saved SIL run and write a capsule")
    build.add_argument("--run-dir", default=str(ARTIFACTS / "runs" / "sil"))
    build.add_argument("--run-id", default="147")
    build.add_argument("--output", default=str(ARTIFACTS))

    analyze = sub.add_parser("analyze", help="alias of build-capsule")
    analyze.add_argument("--run-dir", default=str(ARTIFACTS / "runs" / "sil"))
    analyze.add_argument("--run-id", default="147")
    analyze.add_argument("--output", default=str(ARTIFACTS))

    replay = sub.add_parser("replay", help="open-loop and closed-loop capsule replay")
    replay.add_argument("--capsule", default=str(ARTIFACTS / "capsule_RUN_147"))

    verify = sub.add_parser("verify", help="counterfactual with staleness removed")
    verify.add_argument("--capsule", default=str(ARTIFACTS / "capsule_RUN_147"))
    verify.add_argument("--nominal", default=str(ARTIFACTS / "runs" / "local"))
    verify.add_argument("--sil", default=str(ARTIFACTS / "runs" / "sil"))

    demo = sub.add_parser("demo-e2e", help="local PASS, SIL FAIL, capsule, replay, counterfactual")
    _add_backend_args(demo)
    demo.add_argument("--run-id", default="147")

    args = parser.parse_args(argv)
    if args.command == "run-local":
        bundle = run_local(**_backend_kwargs(args), verbose=True, output_dir=ARTIFACTS / "runs" / "local")
        _print_judge("local", bundle)
        return 0
    if args.command == "run-sil":
        overrun = None if args.min_overrun_ms is None else args.min_overrun_ms / 1000.0
        bundle = run_sil(
            **_backend_kwargs(args),
            workload_count=args.workloads,
            min_overrun_s=overrun,
            verbose=True,
            output_dir=ARTIFACTS / "runs" / "sil",
        )
        _print_judge("sil", bundle)
        print(f"mode: {bundle.mode}")
        return 0
    if args.command in ("build-capsule", "analyze"):
        bundle = load_bundle(Path(args.run_dir))
        capsule = analyze_bundle(bundle, Path(args.output), run_id=args.run_id)
        print(f"capsule: {capsule}")
        return 0
    if args.command == "replay":
        capsule = Path(args.capsule)
        opened = replay_open_loop(load_planning_rows(capsule))
        closed = replay_closed_loop(capsule)
        print(
            f"open-loop {'MATCH' if opened['match'] else 'MISMATCH'} "
            f"steps={opened['steps']} max_abs={opened['max_abs_accel_error']}"
        )
        collided = closed.collision_time_s is not None or closed.min_gap_m <= 0.0
        print(
            f"closed-loop {'FAIL' if collided else 'PASS'} "
            f"collision_time_s={closed.collision_time_s} min_gap_m={closed.min_gap_m:.3f}"
        )
        return 0 if opened["match"] else 1
    if args.command == "verify":
        nominal = load_bundle(Path(args.nominal))
        sil = load_bundle(Path(args.sil))
        result = verify_with_reference(Path(args.capsule), nominal.trajectory, sil.trajectory)
        print(result["statement"])
        print(f"counterfactual: {result['counterfactual']['verdict']} min_gap_m={result['counterfactual']['min_gap_m']:.3f}")
        print(f"closed-loop: {result['closed_loop_replay']['verdict']}")
        return 0 if result["cause_isolated"] else 1
    if args.command == "demo-e2e":
        demo_e2e(backend=args.backend, seed=args.seed, run_id=args.run_id, verbose=True)
        return 0
    parser.error(f"unknown command {args.command}")
    return 2


def _add_backend_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--backend", default="esmini", choices=["esmini", "kinematic", "carla"])
    parser.add_argument("--carla-host", default="localhost")
    parser.add_argument("--carla-port", type=int, default=2000)
    parser.add_argument("--allow-carla-mock", action="store_true")
    parser.add_argument("--seed", type=int, default=147)
    parser.add_argument("--duration", type=float, default=8.5)


def _backend_kwargs(args) -> dict:
    return {
        "backend": args.backend,
        "seed": args.seed,
        "duration_s": args.duration,
        "carla_host": args.carla_host,
        "carla_port": args.carla_port,
        "allow_carla_mock": args.allow_carla_mock,
    }


def _print_judge(label: str, bundle) -> None:
    verdict = judge(bundle)
    print(
        f"[{label}] {verdict['verdict']} min_gap_m={bundle.min_gap_m:.3f} "
        f"collision_time_s={bundle.collision_time_s} brake_onset_s={bundle.brake_onset_s} "
        f"max_data_age_ms={bundle.max_data_age_ms:.0f}"
    )
    for reason in verdict["reasons"]:
        print(f"  {reason}")


if __name__ == "__main__":
    sys.exit(main())
