"""Run a developer's Controller on real CARLA for a cross-simulator scenario, filmed, repeated when the scenario asks for it.

    python -m handoff.rerun_local bundle.json --backend carla --level sil -o result.json   (the runner does this)

sensor_race repeats the same run N times with identical settings (sync mode, dt 0.05 s, same map, same spawn,
same code; no Traffic Manager or random generator is involved) and reports how often the verdict differs:
"같은 조건 반복 실행 시 판정 불일치율". It does not claim which engine effect (thread timing, floating point,
physics scheduling) caused a given difference; it records what the controller read and the machine load.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from handoff.xsim.common import DT_S
from handoff.xsim.scenarios import build, run


def controller_source(bundle: dict) -> str:
    over = bundle.get("overrides") or {}
    if len(over) != 1:
        raise ValueError("xsim 묶음에는 컨트롤러 파일이 하나 있어야 해요")
    return next(iter(over.values()))


def spread(reps: list[dict]) -> dict:
    """How far the repetitions drift apart: per tick against repetition 1, and at the end."""
    base = reps[0]["ticks"]
    worst_s = worst_y = 0.0
    for r in reps[1:]:
        for a, b in zip(base, r["ticks"]):
            worst_s, worst_y = max(worst_s, abs(a["s"] - b["s"])), max(worst_y, abs(a["e_y"] - b["e_y"]))
    gaps = [r["min_gap_m"] for r in reps if r.get("min_gap_m") is not None]
    ends = [r["ticks"][-1]["s"] for r in reps if r["ticks"]]
    return {"max_ds_vs_run1_cm": round(100 * worst_s, 1), "max_dy_vs_run1_cm": round(100 * worst_y, 1),
            "min_gap_range_m": [round(min(gaps), 4), round(max(gaps), 4)] if gaps else None,
            "min_gap_spread_cm": round(100 * (max(gaps) - min(gaps)), 1) if gaps else None,
            "final_s_spread_cm": round(100 * (max(ends) - min(ends)), 1) if ends else None}


def record(bundle: dict, out: Path, *, repeats: int | None = None, video: bool = True) -> dict:
    from handoff import videos
    from handoff.xsim.carla_world import CarlaXWorld, LoadSampler

    sc = build(bundle["scenario"], bundle.get("parameter_value"))
    source = controller_source(bundle)
    n = repeats or int(bundle.get("repeats") or sc.repeats)
    out.mkdir(parents=True, exist_ok=True)
    reps, featured, featured_dir, server, town = [], None, None, None, None
    started = time.time()
    for i in range(n):
        rep_dir = out / f"rep{i:02d}"
        t0 = time.time()
        world = CarlaXWorld(sc, frames_dir=rep_dir if video else None)
        try:
            server, town = world.client.get_server_version(), world.world.get_map().name
            with LoadSampler() as load:
                result = run(sc, world, source, seed=int(bundle.get("seed", 0)), code_label=bundle.get("label") or "")
        finally:
            world.close()  # run() closes too; this covers a failure before or inside it (close is idempotent)
        result["frames"] = world.frames
        result["load"] = load.summary()
        result["wall_s"] = round(time.time() - t0, 1)
        result["sensor_arrivals"] = len(getattr(world.sensor, "arrivals", []) or [])
        reps.append(result)
        # Progress for the runner, which counts out/frames/*.png: one empty marker per filmed tick (not images).
        marks = out / "frames"
        marks.mkdir(exist_ok=True)
        for k in range(len(world.frames)):
            (marks / f"rep{i:02d}_{k:06d}.png").touch()
        print(f"rep {i + 1}/{n}: {result['verdict']} contact {result['contact_s']} min_gap {result['min_gap_m']} "
              f"stale {result['xsim'].get('stale_reads')} gpu {(result['load']['gpu_util_pct'] or {}).get('mean')}", flush=True)
        keep = featured is None or (featured["verdict"] == "PASS" and result["verdict"] == "FAIL")
        if keep:
            if featured_dir is not None:
                shutil.rmtree(featured_dir, ignore_errors=True)
            featured, featured_dir = result, rep_dir
            featured["xsim"]["featured_rep"] = i + 1
        else:
            shutil.rmtree(rep_dir, ignore_errors=True)
    fails = sum(r["verdict"] == "FAIL" for r in reps)
    summary = {
        "n": n, "fail": fails, "pass": n - fails, "fail_rate": round(fails / n, 3),
        "disagreement_rate": round(min(fails, n - fails) / n, 3),
        "label": "같은 조건 반복 실행 시 판정 불일치율",
        "runs": [{"rep": k + 1, "verdict": r["verdict"], "contact_s": r["contact_s"], "fail_reason": r["fail_reason"], "min_gap_m": r["min_gap_m"],
                  "stop_gap_m": r["xsim"].get("stop_gap_m"), "brake_request_s": r["brake_request_s"], "stale_reads": r["xsim"].get("stale_reads"),
                  "sensor_lags": r["xsim"].get("sensor_lags"), "load": r["load"], "wall_s": r["wall_s"]} for k, r in enumerate(reps)],
        "spread": spread(reps) if n > 1 else None,
        "settings": {"sync": True, "dt": DT_S, "town": town, "seed": int(bundle.get("seed", 0)), "traffic_manager": "사용 안 함 (자동 주행 차 없음)",
                     "random": "실행 코드에 난수 없음 (시드 고정 대상 없음)"},
    }
    run_ = {k: v for k, v in featured.items() if k != "frames"}
    run_["xsim"]["repeats"] = summary
    run_["realism"] = {"name": "sil", "road": "wet 0.8 g (tyres fitted by full stop)", "sync": True, "dt": DT_S}
    run_["recording"] = {"server_version": server, "town": town, "wall_s": round(time.time() - started, 1),
                         "camera": {"width": 960, "height": 540, "fov": 90, "pose": "10 m behind, 5.5 m up, pitch -17, attached to the ego"}}
    (out / "run.json").write_text(json.dumps(run_), encoding="utf-8")
    if not video:
        return {"run": run_, "meta": None}
    over = bundle.get("overrides") or {}
    meta = {k: run_[k] for k in ("scenario", "simulator", "seed", "verdict", "contact_s", "contact_speed_mps", "min_gap_m", "brake_request_s", "phantom_brake")}
    frames = featured["frames"]
    meta.update(level="sil", value=bundle.get("parameter_value"), dt=DT_S, fps=round(1 / DT_S), t0=frames[0]["t"] if frames else 0.0, frames=frames,
                duration_s=round(len(frames) * DT_S, 3), code_sha=videos.code_sha(over), code_label=bundle.get("label") or "",
                conditions=f"SIL: wet 0.8 g, sync dt {DT_S}s" + (f" | run {featured['xsim']['featured_rep']}/{n}" if n > 1 else ""),
                stack_settings={}, recorded_at=videos.now(), recorder="handoff.xsim.carla_run", **run_["recording"])
    (out / "frames.json").write_text(json.dumps(meta), encoding="utf-8")
    shutil.rmtree(out / "frames", ignore_errors=True)
    videos.encode(featured_dir / "frames", "%06d.png", meta, out / "video.mp4")
    shutil.rmtree(featured_dir, ignore_errors=True)
    return {"run": run_, "meta": meta}
