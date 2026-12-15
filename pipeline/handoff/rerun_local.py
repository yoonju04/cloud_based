"""Rerun a version of a case on the test PC, for example in CARLA, without editing any file.

  1. Download the version's code bundle on the case page (재실행 단계 → "코드 묶음 받기"),
     e.g. cut_in_v2_code.json.
  2. With CARLA running (port 2000):
       python -m handoff.rerun_local cut_in_v2_code.json --backend carla --level sil -o cut_in_sil_carla_v2.json
  3. Upload cut_in_sil_carla_v2.json on the same page.

A CARLA rerun films itself (handoff.record_carla: chase camera, one frame per tick, H.264 MP4) and
the video rides inside the result file as handoff_video, so the one upload in step 3 also stores
the video (S3 on AWS). Needs ffmpeg: on PATH or 'pip install imageio-ffmpeg'.

The edited files in the bundle are served in place of the repository files through the import
hook in handoff.sandbox, so the repository (sil-failure-platform/fidelity included) stays untouched.
"""

from __future__ import annotations

import argparse
import base64
import json
import tempfile
from pathlib import Path

from handoff.sandbox import run_in_process


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="rerun a case version from its code bundle")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--backend", choices=("carla", "esmini", "python"), default="carla")
    parser.add_argument("--level", choices=("sil", "local"), default="sil")
    parser.add_argument("-o", "--out", type=Path, required=True)
    parser.add_argument("--no-video", action="store_true", help="CARLA only: skip the camera (not recommended)")
    parser.add_argument("--work-dir", type=Path, default=None, help="CARLA only: keep frames/video here (a runner watches frames/ for progress)")
    args = parser.parse_args(argv)
    bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    tag = {"capsule_key": bundle["capsule_key"], "version": bundle["version"], "code_sha": bundle["code_sha"]}
    from handoff.xsim.scenarios import is_xsim

    if is_xsim(bundle["scenario"]) and args.backend == "carla":
        from handoff.xsim.carla_run import record as record_xsim

        with tempfile.TemporaryDirectory(prefix="rerun-") as tmp:
            folder = args.work_dir or Path(tmp)
            got = record_xsim(bundle, folder, repeats=bundle.get("repeats"), video=not args.no_video)
            run = got["run"]
            if got["meta"] is not None:
                run["handoff_video"] = {"meta": got["meta"], "mp4_base64": base64.b64encode((folder / "video.mp4").read_bytes()).decode(),
                                        "recording": run.get("recording")}
    elif is_xsim(bundle["scenario"]):
        from handoff.xsim.carla_run import controller_source
        from handoff.xsim.scenarios import run_local

        run = run_local(bundle["scenario"], bundle.get("parameter_value"), controller_source(bundle), backend=args.backend,
                        seed=int(bundle.get("seed", 0)), code_label=bundle.get("label") or "")
    elif args.backend == "carla" and not args.no_video:
        from handoff.record_carla import record

        with tempfile.TemporaryDirectory(prefix="rerun-") as tmp:
            folder = args.work_dir or Path(tmp)
            meta = record(bundle["scenario"], bundle["parameter_value"], bundle["seed"], args.level, bundle["overrides"], folder,
                          code_label=f"{bundle.get('version') or bundle.get('label') or 'handover'} code")
            run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
            run["handoff_video"] = {"meta": meta, "mp4_base64": base64.b64encode((folder / "video.mp4").read_bytes()).decode(),
                                    "recording": run.get("recording")}
    else:
        job = {"id": args.level, "scenario": bundle["scenario"], "value": bundle["parameter_value"], "seed": bundle["seed"], "realism": args.level, "backend": args.backend}
        [out] = run_in_process(bundle["overrides"], [job])
        if not out["ok"]:
            print(out["error"])
            return 1
        run = out["result"]
    run.pop("recording", None)
    run["handoff_rerun"] = tag
    args.out.write_text(json.dumps(run), encoding="utf-8")
    video = " + video" if "handoff_video" in run else ""
    print(f"{args.out}: {run['verdict']} (min gap {run['min_gap_m']} m, contact {run['contact_s']}){video}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
