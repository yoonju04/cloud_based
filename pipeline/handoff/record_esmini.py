"""The esmini run path with recording built in: esmini's own viewer films every step.

Runs the same fidelity.run.run as the local runs (EsminiWorld, the scenario's OpenSCENARIO from
fidelity/openscenario.py) with esmini saving each rendered frame (SE_SaveImagesToFile), then makes
an H.264 MP4. esmini needs an OpenGL context; on a server without a display it runs under Xvfb
with Mesa's software renderer (no GPU). handoff.render calls this for every case and rerun.

    ESMINI_LIB_PATH=/opt/esmini/bin/libesminiLib.so xvfb-run -a -s "-screen 0 1280x720x24" \
        python -m handoff.record_esmini cut_in --value 14 --seed 0 --level local --out var/rec/cut_in_local
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import sys
import time
from pathlib import Path

from handoff import sandbox
from handoff.record_carla import resolve

CAMERA_RUBBER_BAND = 2  # esmini camera mode that follows behind the focused car


def record(scenario_key: str, value: float | None, seed: int, level: str, overrides: dict[str, str], out: Path, *,
           code_label: str = "", stack_settings: dict | None = None, camera: int = CAMERA_RUBBER_BAND, keep_frames: bool = False) -> dict:
    from handoff import videos

    if str(sandbox.PLATFORM) not in sys.path:
        sys.path.insert(0, str(sandbox.PLATFORM))
    sandbox._install(overrides)
    frames_dir = (out / "frames").resolve()
    frames_dir.mkdir(parents=True, exist_ok=True)
    here = os.getcwd()
    started = time.time()
    try:
        from dataclasses import asdict

        from fidelity.realism import LOCAL, SIL
        from fidelity.run import run
        from fidelity.scenarios import DT_S, build
        from fidelity.world import EsminiWorld

        realism = {"local": LOCAL, "sil": SIL}[level]
        scenario = build(scenario_key, value)
        os.chdir(frames_dir)  # esmini writes screen_shot_NNNNN.tga into the working folder
        world = EsminiWorld(scenario, DT_S, viewer=True)
        lib = world.lib
        lib.SE_SetCameraMode.argtypes = [ctypes.c_int]
        lib.SE_SetCameraObjectFocus.argtypes = [ctypes.c_int]
        lib.SE_SaveImagesToFile.argtypes = [ctypes.c_int]
        lib.SE_SetCameraObjectFocus(world.ids["Ego"])
        lib.SE_SetCameraMode(camera)
        lib.SE_SaveImagesToFile(-1)
        times: list[float] = []
        result = run(scenario, realism, "esmini", seed=seed, world=world, on_tick=lambda tick: times.append(tick["t"]))
    finally:
        os.chdir(here)
        sandbox._install({})
    shots = sorted(frames_dir.glob("screen_shot_*.tga"))
    record_ = result.to_dict()
    record_["realism"] = asdict(realism)
    record_["recording"] = {"esmini": "v3.12.1 (libesminiLib)", "viewer": "esmini OSG viewer" + (", Xvfb" if os.environ.get("XVFB_RUN") or "xvfb" in os.environ.get("XAUTHORITY", "") else ""),
                            "camera_mode": camera, "wall_s": round(time.time() - started, 1)}
    (out / "run.json").write_text(json.dumps(record_), encoding="utf-8")
    # esmini renders once per SE_StepDT, so image i shows the state after the step taken at tick i.
    extra = max(0, len(shots) - len(times))
    for shot in shots[:extra]:
        shot.unlink()
    shots = shots[extra:]
    for i, shot in enumerate(shots):  # contiguous numbering for the encoder
        shot.rename(frames_dir / f"f_{i:05d}.tga")
    frames = [{"file": f"f_{i:05d}.tga", "t": round(times[i] + DT_S, 4)} for i in range(len(shots))]
    meta = {k: record_[k] for k in ("scenario", "simulator", "seed", "verdict", "contact_s", "contact_speed_mps", "min_gap_m", "brake_request_s", "phantom_brake")}
    meta.update(level=level, value=value, dt=DT_S, fps=round(1 / DT_S), t0=frames[0]["t"] if frames else 0.0, frames=frames,
                duration_s=round(len(frames) * DT_S, 3), code_sha=videos.code_sha(overrides), code_label=code_label, stack_settings=stack_settings or {},
                recorded_at=videos.now(), recorder="handoff.record_esmini", **record_["recording"])
    (out / "frames.json").write_text(json.dumps(meta), encoding="utf-8")
    videos.encode(frames_dir, "f_%05d.tga", meta, out / "video.mp4")
    if not keep_frames:
        shutil.rmtree(frames_dir, ignore_errors=True)
    return meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario")
    parser.add_argument("--value", type=float, default=None)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--level", choices=("local", "sil"), default="local")
    parser.add_argument("--set", action="append", default=[])
    parser.add_argument("--overrides", type=Path, default=None)
    parser.add_argument("--label", default=None)
    parser.add_argument("--camera", type=int, default=CAMERA_RUBBER_BAND)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    settings = dict(item.split("=", 1) for item in args.set)
    overrides, label = resolve(settings, args.overrides)
    meta = record(args.scenario, args.value, args.seed, args.level, overrides, args.out, code_label=args.label or label, stack_settings=settings, camera=args.camera)
    print(json.dumps({k: v for k, v in meta.items() if k != "frames"} | {"n_frames": len(meta["frames"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
