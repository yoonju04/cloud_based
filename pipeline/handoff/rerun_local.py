"""Rerun a version of a case on the test PC, for example in CARLA, without editing any file.

  1. Download the version's code bundle on the case page (재실행 단계 → "코드 묶음 받기"),
     e.g. cut_in_v2_code.json.
  2. With CARLA running (port 2000):
       python -m handoff.rerun_local cut_in_v2_code.json --backend carla --level sil -o cut_in_sil_carla_v2.json
  3. Upload cut_in_sil_carla_v2.json on the same page.

The edited files in the bundle are served in place of the repository files through the import
hook in handoff.sandbox, so the repository (sil-failure-platform/fidelity included) stays untouched.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from handoff.sandbox import run_in_process


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="rerun a case version from its code bundle")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--backend", choices=("carla", "esmini", "python"), default="carla")
    parser.add_argument("--level", choices=("sil", "local"), default="sil")
    parser.add_argument("-o", "--out", type=Path, required=True)
    args = parser.parse_args(argv)
    bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    job = {"id": args.level, "scenario": bundle["scenario"], "value": bundle["parameter_value"], "seed": bundle["seed"], "realism": args.level, "backend": args.backend}
    [out] = run_in_process(bundle["overrides"], [job])
    if not out["ok"]:
        print(out["error"])
        return 1
    run = out["result"]
    run["handoff_rerun"] = {"capsule_key": bundle["capsule_key"], "version": bundle["version"], "code_sha": bundle["code_sha"]}
    args.out.write_text(json.dumps(run), encoding="utf-8")
    print(f"{args.out}: {run['verdict']} (min gap {run['min_gap_m']} m, contact {run['contact_s']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
