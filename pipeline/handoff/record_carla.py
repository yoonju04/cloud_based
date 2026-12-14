"""The CARLA run path with recording built in: every run through here films itself.

A chase camera (10 m behind, 5.5 m up) rides on the ego and saves one frame per simulation tick;
after the run the frames become an H.264 MP4 with frames.json (simulation time of every frame)
and run.json (the run record, same shape as fidelity/records). It drives the same fidelity.run.run
as every SIL run; a developer's version is served through handoff.sandbox's import hook, so
nothing in sil-failure-platform changes. Used by:

* handoff.rerun_local --backend carla (stage-5 CARLA rerun; the video rides inside the result file)
* this module's CLI for plain SIL runs, with --api to upload to the case store (POST /v1/videos)

    set CARLA_PORT=2000 & set CARLA_TOWN=Town04_Opt
    python -m handoff.record_carla cut_in --value 14 --seed 0 --level sil --out var/rec/cut_in_sil --api http://127.0.0.1:8089
"""

from __future__ import annotations

import argparse
import json
import queue
import re
import shutil
import sys
import time
from pathlib import Path

from handoff import sandbox

STACK = "sil-failure-platform/fidelity/stack.py"
WIDTH, HEIGHT, FOV = 960, 540, 90
TAIL_TICKS = 40  # one second after the run ends, so the contact is on screen


def patched_stack(settings: dict[str, str]) -> dict[str, str]:
    if not settings:
        return {}
    source = sandbox.read_source(STACK)
    for name, value in settings.items():
        source, n = re.subn(rf"^({name}\s*=\s*)[^#\s]+", rf"\g<1>{value}", source, count=1, flags=re.M)
        if n != 1:
            raise SystemExit(f"{name} is not a constant in stack.py")
    return {STACK: source}


def resolve(settings: dict[str, str], overrides_file: Path | None) -> tuple[dict[str, str], str]:
    """Overrides that differ from the repository, and a label for the video."""
    over = json.loads(overrides_file.read_text(encoding="utf-8")) if overrides_file else patched_stack(settings)
    over = {p: s for p, s in over.items() if s != sandbox.read_source(p)}
    if not over:
        return over, "stack as sent (v1)"
    if settings and not overrides_file:
        return over, "stack: " + " ".join(f"{k}={v}" for k, v in sorted(settings.items()))
    return over, "code " + ", ".join(p.split("/")[-1] for p in sorted(over))


def recording_world(base, out: Path, ext: str):
    """A CarlaWorld subclass with a chase camera. Defined after the import hook is installed."""

    class RecordingWorld(base):
        def __init__(self, *args, **kwargs) -> None:
            self.frames: list[dict] = []
            self._camera = None
            super().__init__(*args, **kwargs)
            library = self.world.get_blueprint_library()
            bp = library.find("sensor.camera.rgb")
            for key, value in {"image_size_x": str(WIDTH), "image_size_y": str(HEIGHT), "fov": str(FOV), "sensor_tick": "0.0"}.items():
                bp.set_attribute(key, value)
            pose = self.carla.Transform(self.carla.Location(x=-10.0, z=5.5), self.carla.Rotation(pitch=-17.0))
            self._camera = self.world.spawn_actor(bp, pose, attach_to=self.ego)
            self._actors.append(self._camera)
            self._images: queue.Queue = queue.Queue()
            self._camera.listen(self._images.put)
            (out / "frames").mkdir(parents=True, exist_ok=True)

        def _tick(self) -> None:
            super()._tick()
            self._grab(self.t + self.dt)  # step() advances self.t after the tick; the image already shows that time

        def _grab(self, t: float) -> None:
            if self._camera is None:
                return
            frame = self.world.get_snapshot().frame
            image = self._images.get(timeout=20.0)
            while image.frame < frame:
                image = self._images.get(timeout=20.0)
            name = f"{len(self.frames):06d}.{ext}"
            image.save_to_disk(str(out / "frames" / name))
            self.frames.append({"file": name, "t": round(t, 4), "frame": frame})

        def close(self) -> None:
            if self._camera is not None and self._actors:
                for _ in range(TAIL_TICKS):  # the car keeps its last pedal; nothing is driven any more
                    self.world.tick()
                    self.t += self.dt
                    self._grab(self.t)
                self._camera.stop()
            super().close()

    return RecordingWorld


def record(scenario_key: str, value: float | None, seed: int, level: str, overrides: dict[str, str], out: Path, *,
           code_label: str = "", stack_settings: dict | None = None, keep_frames: bool = False) -> dict:
    """One CARLA run, filmed. Writes out/{video.mp4, frames.json, run.json} and returns frames.json."""
    from handoff import videos

    if str(sandbox.PLATFORM) not in sys.path:
        sys.path.insert(0, str(sandbox.PLATFORM))
    sandbox._install(overrides)
    try:
        from dataclasses import asdict

        from fidelity.realism import LOCAL, SIL
        from fidelity.run import run
        from fidelity.scenarios import DT_S, build
        from fidelity.world_carla import CarlaWorld

        realism = {"local": LOCAL, "sil": SIL}[level]
        scenario = build(scenario_key, value)
        out.mkdir(parents=True, exist_ok=True)
        started = time.time()
        world = recording_world(CarlaWorld, out, "png")(scenario, DT_S, realism)
        server = world.client.get_server_version()
        result = run(scenario, realism, "carla", seed=seed, world=world)
    finally:
        sandbox._install({})
    record_ = result.to_dict()
    record_["realism"] = asdict(realism)
    record_["recording"] = {"server_version": server, "town": world.world.get_map().name, "camera": {"width": WIDTH, "height": HEIGHT, "fov": FOV,
                            "pose": "10 m behind, 5.5 m up, pitch -17, attached to the ego"}, "wall_s": round(time.time() - started, 1)}
    (out / "run.json").write_text(json.dumps(record_), encoding="utf-8")
    meta = {k: record_[k] for k in ("scenario", "simulator", "seed", "verdict", "contact_s", "contact_speed_mps", "min_gap_m", "brake_request_s", "phantom_brake")}
    meta.update(level=level, value=value, dt=DT_S, fps=round(1 / DT_S), t0=world.frames[0]["t"] if world.frames else 0.0, frames=world.frames,
                duration_s=round(len(world.frames) * DT_S, 3), code_sha=videos.code_sha(overrides), code_label=code_label,
                stack_settings=stack_settings or {}, recorded_at=videos.now(), recorder="handoff.record_carla", **record_["recording"])
    (out / "frames.json").write_text(json.dumps(meta), encoding="utf-8")
    videos.encode(out / "frames", "%06d.png", meta, out / "video.mp4")
    if not keep_frames:
        shutil.rmtree(out / "frames", ignore_errors=True)
    return meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario")
    parser.add_argument("--value", type=float, default=None)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--level", choices=("local", "sil"), default="sil")
    parser.add_argument("--set", action="append", default=[], help="NAME=VALUE for a constant in fidelity/stack.py")
    parser.add_argument("--overrides", type=Path, default=None, help="JSON {repo path: source}, e.g. the overrides of a code bundle")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--keep-frames", action="store_true")
    parser.add_argument("--api", default=None, help="upload the recording to this handoff API (POST /v1/videos)")
    args = parser.parse_args(argv)
    settings = dict(item.split("=", 1) for item in args.set)
    overrides, label = resolve(settings, args.overrides)
    meta = record(args.scenario, args.value, args.seed, args.level, overrides, args.out, code_label=label, stack_settings=settings, keep_frames=args.keep_frames)
    print(json.dumps({k: v for k, v in meta.items() if k != "frames"} | {"n_frames": len(meta["frames"])}))
    if args.api:
        from handoff.videos import post

        print("uploaded", post(args.api, args.out).get("id"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
