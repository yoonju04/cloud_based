"""Local run, cloud SIL run, capsule, replay, and the four-step demo."""

from __future__ import annotations

import math
from pathlib import Path

from adapters.scenario import parse_xosc
from evaluation.failure_oracle import judge
from evaluation.scenario_runner import run_realtime_scenario
from evaluation.workload_generator import default_workload_count
from our_product.capsule_builder import build_capsule
from our_product.verification import verify_with_reference
from telemetry.recorder import save_bundle

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = PLATFORM_ROOT / "artifacts"

DURATION_S = 8.5
PROBE_S = 1.4
GUARANTEED_OVERRUN_S = 0.25
ESCALATED_OVERRUN_S = 0.35

STEP_LINES = [
    "[Step 1] Local Naive Run (esmini/local) -> PASS",
    "[Step 2] Cloud SIL Run (with Background CPU Workloads) -> FAIL (Perception Overrun & Stale Input)",
    "[Step 3] Our Product: Analyze + A2A Slice Expand + Build Capsule -> artifacts/capsule_RUN_147/ created",
    "[Step 4] Local Replay (with Capsule) & Counterfactual Verification -> Capsule Replay FAIL (reproduced!) + Counterfactual PASS (cause isolated)",
]


def run_local(
    *,
    backend: str = "esmini",
    seed: int = 147,
    duration_s: float = DURATION_S,
    carla_host: str = "localhost",
    carla_port: int = 2000,
    allow_carla_mock: bool = False,
    verbose: bool = False,
    output_dir: Path | None = None,
):
    print(f"[run-local] backend={backend} duration={duration_s:.1f}s perception=light workloads=0", flush=True)
    bundle = run_realtime_scenario(
        duration_s=duration_s,
        intensity="light",
        min_overrun_s=0.0,
        workload_count=0,
        backend=backend,
        name="local_naive",
        mode="local-naive",
        seed=seed,
        carla_host=carla_host,
        carla_port=carla_port,
        allow_carla_mock=allow_carla_mock,
        verbose=verbose,
    )
    if output_dir is not None:
        save_bundle(output_dir, bundle)
    return bundle


def run_sil(
    *,
    backend: str = "esmini",
    seed: int = 147,
    duration_s: float = DURATION_S,
    workload_count: int | None = None,
    min_overrun_s: float | None = None,
    carla_host: str = "localhost",
    carla_port: int = 2000,
    allow_carla_mock: bool = False,
    verbose: bool = False,
    output_dir: Path | None = None,
):
    """Cloud SIL: real background processes, escalate to a CPU time floor if needed."""
    count = default_workload_count() if workload_count is None else workload_count
    params = parse_xosc()
    if min_overrun_s is None:
        print(
            f"[run-sil] probe {PROBE_S:.1f}s with {count} background processes, heavy perception, no time floor",
            flush=True,
        )
        probe = run_realtime_scenario(
            duration_s=PROBE_S,
            intensity="heavy",
            min_overrun_s=0.0,
            workload_count=count,
            backend=backend,
            params=params,
            name="sil_probe",
            mode="probe",
            seed=seed,
            carla_host=carla_host,
            carla_port=carla_port,
            allow_carla_mock=allow_carla_mock,
            verbose=False,
        )
        stats = probe.perception_duration_stats()
        natural = stats["p95_s"] >= 0.15 and probe.max_data_age_ms >= 120
        if natural:
            chosen = 0.0
            mode = "workload-contention"
        else:
            chosen = GUARANTEED_OVERRUN_S
            mode = "workload-contention+guaranteed-min-overrun"
        print(
            f"[run-sil] probe p95={stats['p95_s'] * 1000:.1f} ms max={stats['max_s'] * 1000:.1f} ms "
            f"max_data_age={probe.max_data_age_ms:.0f} ms -> mode={mode}",
            flush=True,
        )
    else:
        probe = None
        chosen = min_overrun_s
        mode = "workload-contention" if chosen <= 0 else "workload-contention+guaranteed-min-overrun"
        stats = None

    print(
        f"[run-sil] scenario duration={duration_s:.1f}s workloads={count} min_overrun_ms={chosen * 1000:.0f}",
        flush=True,
    )
    bundle = run_realtime_scenario(
        duration_s=duration_s,
        intensity="heavy",
        min_overrun_s=chosen,
        workload_count=count,
        backend=backend,
        params=params,
        name="sil_failure",
        mode=mode,
        seed=seed,
        carla_host=carla_host,
        carla_port=carla_port,
        allow_carla_mock=allow_carla_mock,
        verbose=verbose,
    )
    verdict = judge(bundle)
    if chosen > 0 and not verdict["collision"] and min_overrun_s is None and chosen < ESCALATED_OVERRUN_S:
        print(
            f"[run-sil] guaranteed {chosen * 1000:.0f} ms did not collide "
            f"(min_gap={bundle.min_gap_m:.3f} m). Retrying at {ESCALATED_OVERRUN_S * 1000:.0f} ms.",
            flush=True,
        )
        mode = "workload-contention+guaranteed-min-overrun-350ms"
        bundle = run_realtime_scenario(
            duration_s=duration_s,
            intensity="heavy",
            min_overrun_s=ESCALATED_OVERRUN_S,
            workload_count=count,
            backend=backend,
            params=params,
            name="sil_failure",
            mode=mode,
            seed=seed,
            carla_host=carla_host,
            carla_port=carla_port,
            allow_carla_mock=allow_carla_mock,
            verbose=verbose,
        )
        chosen = ESCALATED_OVERRUN_S
    bundle.mode = mode
    bundle.runtime_config["mode"] = mode
    bundle.runtime_config["min_overrun_s"] = chosen
    bundle.runtime_config["workload_count"] = count
    if stats is not None:
        bundle.runtime_config["probe"] = {
            "duration_s": PROBE_S,
            "p95_s": stats["p95_s"],
            "max_s": stats["max_s"],
            "mean_s": stats["mean_s"],
            "max_data_age_ms": probe.max_data_age_ms,
            "workload_count": count,
        }
    if output_dir is not None:
        save_bundle(output_dir, bundle)
    return bundle


def analyze_bundle(bundle, output_root: Path, run_id: str = "147") -> Path:
    return build_capsule(bundle, output_root, run_id=run_id)


def demo_e2e(
    *,
    backend: str = "esmini",
    seed: int = 147,
    run_id: str = "147",
    output_root: Path | None = None,
    verbose: bool = True,
) -> dict:
    root = Path(output_root) if output_root else ARTIFACTS
    root.mkdir(parents=True, exist_ok=True)
    local = run_local(
        backend=backend,
        seed=seed,
        verbose=verbose,
        output_dir=root / "runs" / "local",
    )
    local_judge = judge(local)
    sil = run_sil(
        backend=backend,
        seed=seed,
        verbose=verbose,
        output_dir=root / "runs" / "sil",
    )
    sil_judge = judge(sil)
    capsule_dir = analyze_bundle(sil, root, run_id=run_id)
    verified = verify_with_reference(capsule_dir, local.trajectory, sil.trajectory)
    lines = list(STEP_LINES)
    # The printed table is the contract. Refuse to claim it if a step did not land.
    problems = []
    if local_judge["verdict"] != "PASS":
        problems.append(f"local verdict {local_judge}")
    if sil_judge["verdict"] != "FAIL" or not sil_judge["collision"]:
        problems.append(f"sil verdict {sil_judge}")
    if not capsule_dir.is_dir():
        problems.append("capsule directory missing")
    if not verified["closed_loop_replay"]["collision"]:
        problems.append(f"closed loop did not collide: {verified['closed_loop_replay']}")
    if verified["counterfactual"]["verdict"] != "PASS":
        problems.append(f"counterfactual {verified['counterfactual']}")
    if not verified["open_loop"]["match"]:
        problems.append(f"open loop {verified['open_loop']}")
    print("")
    if problems:
        print("demo-e2e did not meet the four-step contract:")
        for problem in problems:
            print(f"  - {problem}")
        raise SystemExit(1)
    for line in lines:
        print(line)
    _print_details(local, local_judge, sil, sil_judge, capsule_dir, verified)
    return {
        "lines": lines,
        "local": local,
        "local_judge": local_judge,
        "sil": sil,
        "sil_judge": sil_judge,
        "capsule_dir": capsule_dir,
        "verified": verified,
    }


def _print_details(local, local_judge, sil, sil_judge, capsule_dir, verified) -> None:
    local_stats = local.perception_duration_stats()
    sil_stats = sil.perception_duration_stats()
    delay = None
    if local.brake_onset_s is not None and sil.brake_onset_s is not None:
        delay = sil.brake_onset_s - local.brake_onset_s
    report = (capsule_dir / "investigation_report.json").read_text(encoding="utf-8")
    revision = "2" if '"revision": 2' in report else "1"
    print("")
    print("details")
    print(f"  simulator: {local.simulator}")
    print(f"  sil mode: {sil.mode}")
    print(f"  local min_gap_m: {_fmt(local.min_gap_m)}  min_ttc_s: {_fmt(local.min_ttc_s)}  brake_onset_s: {local.brake_onset_s}")
    print(f"  local perception mean/max ms: {local_stats['mean_s'] * 1000:.1f} / {local_stats['max_s'] * 1000:.1f}")
    print(
        f"  sil collision_time_s: {sil.collision_time_s}  min_gap_m: {_fmt(sil.min_gap_m)}  "
        f"max_data_age_ms: {_fmt(sil.max_data_age_ms)}"
    )
    print(
        f"  sil perception overruns: {sil_stats['overrun_count']}  "
        f"mean/p95/max ms: {sil_stats['mean_s'] * 1000:.1f} / {sil_stats['p95_s'] * 1000:.1f} / {sil_stats['max_s'] * 1000:.1f}"
    )
    print(f"  braking onset delay_s (sil - local): {delay}")
    print(f"  capsule: {capsule_dir.relative_to(PLATFORM_ROOT) if capsule_dir.is_relative_to(PLATFORM_ROOT) else capsule_dir}")
    print(f"  capsule revision marker: {revision}")
    print(
        f"  open-loop: {'MATCH' if verified['open_loop']['match'] else 'MISMATCH'} "
        f"{verified['open_loop']['steps']} steps  max_abs_accel_error={verified['open_loop']['max_abs_accel_error']}"
    )
    print(
        f"  closed-loop replay: {verified['closed_loop_replay']['verdict']} "
        f"collision_time_s={verified['closed_loop_replay']['collision_time_s']} "
        f"min_gap_m={_fmt(verified['closed_loop_replay']['min_gap_m'])}"
    )
    print(
        f"  counterfactual: {verified['counterfactual']['verdict']} "
        f"min_gap_m={_fmt(verified['counterfactual']['min_gap_m'])} "
        f"brake_onset_s={verified['counterfactual']['brake_onset_s']}"
    )
    print(f"  oracle local: {local_judge['verdict']} ({'; '.join(local_judge['reasons'])})")
    print(f"  oracle sil: {sil_judge['verdict']} ({'; '.join(sil_judge['reasons'])})")


def _fmt(value) -> str:
    if value is None or (isinstance(value, float) and math.isinf(value)):
        return "None"
    return f"{float(value):.3f}"
