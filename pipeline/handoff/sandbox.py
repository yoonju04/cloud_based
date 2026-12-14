"""Run the software under test with a developer's edited source, without touching the files on disk.

The developer edits a file of the stack in the browser (the tracker in
sil-failure-platform/fidelity/stack.py, the planner in
sil-failure-platform/autonomy/planning.py, ...). The edit is kept as a patch on
the case. To run it, this module serves the edited source in place of the file
through an import hook, in a fresh child process, then calls the same
fidelity.run.run the experiments use. The repository files stay as they are.

Run as a module it reads jobs as JSON on stdin and writes results on stdout:
  {"overrides": {"<repo path>": "<source>"}, "jobs": [{"id", "scenario", "value", "seed", "realism", "backend"}]}
"""

from __future__ import annotations

import importlib.abc
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLATFORM = Path(os.environ.get("HANDOFF_PLATFORM_DIR") or ROOT / "sil-failure-platform")

# Files a developer may edit in the case screen: repo path -> module name.
EDITABLE: dict[str, str] = {
    "sil-failure-platform/autonomy/planning.py": "autonomy.planning",
    "sil-failure-platform/autonomy/control.py": "autonomy.control",
    "sil-failure-platform/fidelity/stack.py": "fidelity.stack",
}
TIMEOUT_S = float(os.environ.get("HANDOFF_SANDBOX_TIMEOUT_S", "120"))


def source_path(path: str) -> Path:
    if path not in EDITABLE:
        raise KeyError(path)
    return PLATFORM / Path(path).relative_to("sil-failure-platform")


def read_source(path: str) -> str:
    return source_path(path).read_text(encoding="utf-8")


class _Override(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, sources: dict[str, str]) -> None:
        self.sources = sources  # module name -> source

    def find_spec(self, name, path=None, target=None):
        if name not in self.sources:
            return None
        return importlib.util.spec_from_loader(name, self, origin=f"<patched {name}>")

    def create_module(self, spec):
        return None

    def exec_module(self, module) -> None:
        code = compile(self.sources[module.__name__], f"<patched {module.__name__}>", "exec")
        exec(code, module.__dict__)


def _install(overrides: dict[str, str]) -> None:
    for name in [m for m in sys.modules if m.split(".")[0] in ("fidelity", "autonomy")]:
        del sys.modules[name]
    sys.meta_path[:] = [f for f in sys.meta_path if not isinstance(f, _Override)]
    if overrides:
        sys.meta_path.insert(0, _Override({EDITABLE[p]: src for p, src in overrides.items()}))


def _run_job(job: dict) -> dict:
    from dataclasses import asdict

    from fidelity.realism import LOCAL, SIL
    from fidelity.run import run
    from fidelity.scenarios import build

    realism = {"local": LOCAL, "sil": SIL}[job["realism"]]
    result = run(build(job["scenario"], job.get("value")), realism, job.get("backend") or "python", seed=int(job.get("seed", 0)))
    out = result.to_dict()
    out["realism"] = asdict(realism)
    return out


def run_in_process(overrides: dict[str, str], jobs: list[dict]) -> list[dict]:
    if str(PLATFORM) not in sys.path:
        sys.path.insert(0, str(PLATFORM))
    _install(overrides)
    results = []
    for job in jobs:
        try:
            results.append({"id": job.get("id"), "ok": True, "result": _run_job(job)})
        except Exception as exc:  # a developer's edit can be broken; say so instead of failing the case
            results.append({"id": job.get("id"), "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    _install({})
    return results


def run_jobs(overrides: dict[str, str], jobs: list[dict]) -> list[dict]:
    """Each call is a new Python process, so one edit never leaks into the next run or into the API."""
    unknown = sorted(set(overrides) - EDITABLE.keys())
    if unknown:
        raise ValueError(f"이 파일은 고칠 수 없어요: {', '.join(unknown)}")
    body = json.dumps({"overrides": overrides, "jobs": jobs})
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(PLATFORM), os.environ.get("PYTHONPATH", "")])}
    done = subprocess.run([sys.executable, "-m", "handoff.sandbox"], input=body, capture_output=True, text=True, timeout=TIMEOUT_S, env=env)
    if done.returncode != 0:
        raise RuntimeError(f"sandbox exited {done.returncode}: {done.stderr.strip()[-500:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def main() -> None:
    body = json.loads(sys.stdin.read())
    results = run_in_process(body.get("overrides") or {}, body.get("jobs") or [])
    sys.stdout.write(json.dumps(results) + "\n")


if __name__ == "__main__":
    main()
