"""Automatic esmini videos on the server: every case and every rerun is filmed without anyone asking.

After a case opens (v1) and after each server rerun (that version), the same code is run again on
esmini with esmini's own viewer recording each step (handoff.record_esmini), local and SIL
conditions, in a fresh child process under Xvfb (software OpenGL, no GPU, so it works on Fargate).
The MP4 + frames.json + run.json go to the object store (S3 on AWS) through handoff.videos.

This is a second run of the same code on esmini, not a screen grab of the Python-world rerun:
the video carries its own result, which can differ slightly from the Python world's.
Without esmini (ESMINI_LIB_PATH) or a display/Xvfb it does nothing and says why (status()).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from handoff import sandbox, videos

TIMEOUT_S = float(os.environ.get("HANDOFF_RENDER_TIMEOUT_S", "240"))
_running: dict[str, set[str]] = {}
_lock = threading.Lock()
_errors: dict[str, str] = {}


def available() -> tuple[bool, str]:
    if os.environ.get("HANDOFF_RENDER_VIDEOS", "auto").lower() in ("0", "off", "false", "no"):
        return False, "HANDOFF_RENDER_VIDEOS=off"
    lib = os.environ.get("ESMINI_LIB_PATH", "")
    if not lib or not Path(lib).is_file():
        return False, "esmini가 설치되지 않았어요(ESMINI_LIB_PATH)"
    if not os.environ.get("DISPLAY") and not shutil.which("xvfb-run"):
        return False, "화면(DISPLAY)도 Xvfb도 없어요"
    if videos.ffmpeg() is None:
        return False, "ffmpeg가 없어요"
    return True, "esmini + Xvfb"


def status(capsule_key: str) -> dict:
    ok, why = available()
    with _lock:
        running = sorted(_running.get(capsule_key, set()))
    return {"available": ok, "reason": why, "rendering": running, "error": _errors.get(capsule_key)}


def schedule(services, tenant: str, capsule_key: str, *, scenario: str, value, seed: int, version: str, overrides: dict[str, str],
             levels: tuple[str, ...] = ("local", "sil"), on_done=None) -> bool:
    """Render in the background (HANDOFF_RENDER_SYNC=1 renders inline, for tests and scripts)."""
    ok, _ = available()
    if not ok:
        return False
    with _lock:
        jobs = _running.setdefault(capsule_key, set())
        if version in jobs:
            return True
        jobs.add(version)

    def work() -> None:
        try:
            made = render(services, tenant, capsule_key, scenario=scenario, value=value, seed=seed, version=version, overrides=overrides, levels=levels)
            _errors.pop(capsule_key, None)
            if on_done and made:
                on_done(made)
        except Exception as exc:  # a video must never break the case
            _errors[capsule_key] = f"{version}: {type(exc).__name__}: {str(exc)[-300:]}"
        finally:
            with _lock:
                _running.get(capsule_key, set()).discard(version)

    if os.environ.get("HANDOFF_RENDER_SYNC") == "1":
        work()
    else:
        threading.Thread(target=work, name=f"render-{capsule_key}-{version}", daemon=True).start()
    return True


def render(services, tenant: str, capsule_key: str, *, scenario: str, value, seed: int, version: str, overrides: dict[str, str],
           levels: tuple[str, ...] = ("local", "sil")) -> list[dict]:
    sha = videos.code_sha(overrides)
    made = []
    for level in levels:
        if videos.lookup(services, tenant, scenario, value, seed, level, "esmini", sha):
            continue  # the same code on the same scene was filmed already (deterministic run)
        with tempfile.TemporaryDirectory(prefix="render-") as tmp:
            folder = Path(tmp)
            (folder / "overrides.json").write_text(json.dumps(overrides), encoding="utf-8")
            command = [sys.executable, "-m", "handoff.record_esmini", scenario, "--seed", str(seed), "--level", level,
                       "--overrides", str(folder / "overrides.json"), "--label", f"{version} code" if overrides else "stack as sent (v1)", "--out", str(folder / "out")]
            if value is not None:
                command[4:4] = ["--value", str(value)]
            if not os.environ.get("DISPLAY"):
                command = ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", *command]
            env = {**os.environ, "XVFB_RUN": "1", "PYTHONPATH": os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(sandbox.PLATFORM), os.environ.get("PYTHONPATH", "")])}
            done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT_S, env=env)
            if done.returncode != 0 or not (folder / "out" / "video.mp4").is_file():
                raise RuntimeError(f"esmini 녹화 실패({level}): {(done.stderr or done.stdout).strip()[-400:]}")
            meta = json.loads((folder / "out" / "frames.json").read_text(encoding="utf-8"))
            meta["how"] = ("서버가 이 버전 코드를 esmini로 다시 돌리며 esmini 뷰어 화면을 매 스텝 자동으로 녹화했어요(Xvfb, GPU 없음). "
                           "Python 월드 재실행 결과와 조금 다를 수 있어요.")
            made.append(videos.save(services, tenant, mp4=(folder / "out" / "video.mp4").read_bytes(), meta=meta,
                                    run=json.loads((folder / "out" / "run.json").read_text(encoding="utf-8")), source="esmini_renderer",
                                    capsule_key=capsule_key, version=version))
    return made
