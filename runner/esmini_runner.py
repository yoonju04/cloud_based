"""esmini runner: the developer's PC takes esmini jobs from the handoff API (handoff.esmini_jobs).

The developer presses "내 PC esmini로 돌리기" on the case page; this process, running on the same PC,
claims the job, runs that version's code with python -m handoff.rerun_local --backend esmini under
local conditions (ideal) and SIL conditions, and uploads both results. Nothing to download or unzip.

Settings (environment or runner/esmini.env.local, not in git):
  HANDOFF_API            server address (AWS ALB or http://127.0.0.1:8088)
  HANDOFF_RUNNER_TOKEN   same shared token as the server (and the CARLA runner)
  ESMINI_LIB_PATH        esminiLib.dll / libesminiLib.so of esmini v3.12.1
  RUNNER_PYTHON          python with pipeline/requirements.txt (default: pipeline/.venv)
  RUNNER_NAME            shown on the page (default: 개발자 PC)

Only the Python standard library is used here.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def env_file(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


env_file(Path(os.environ.get("HANDOFF_ESMINI_RUNNER_ENV", Path(__file__).with_name("esmini.env.local"))))

API = os.environ.get("HANDOFF_API", "http://127.0.0.1:8088").rstrip("/")
TOKEN = os.environ.get("HANDOFF_RUNNER_TOKEN", "")
TENANT = os.environ.get("HANDOFF_TENANT", "")
RUNNER_ID = os.environ.get("ESMINI_RUNNER_ID") or f"{socket.gethostname().lower()}-esmini"
RUNNER_NAME = os.environ.get("RUNNER_NAME", "개발자 PC")
ESMINI_LIB = os.environ.get("ESMINI_LIB_PATH", "")
VENV = REPO / "pipeline" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PYTHON = os.environ.get("RUNNER_PYTHON") or (str(VENV) if VENV.is_file() else sys.executable)
WORK = Path(os.environ.get("RUNNER_WORK", REPO / "runner" / "work-esmini"))
POLL_S = float(os.environ.get("RUNNER_POLL_S", "2"))
JOB_TIMEOUT_S = float(os.environ.get("RUNNER_JOB_TIMEOUT_S", "300"))
LEVEL_KO = {"local": "로컬 조건(이상적)", "sil": "SIL 조건(현실적)"}

current_job: str | None = None


def log(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


def call(path: str, body: dict, timeout: float = 30.0) -> dict:
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"}
    if TENANT:
        headers["X-Tenant"] = TENANT
    request = urllib.request.Request(API + path, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"API {path} -> {exc.code}: {detail}") from None


def esmini_version() -> str:
    for part in Path(ESMINI_LIB).parts[::-1]:
        if part.lower().startswith("esmini") and any(c.isdigit() for c in part):
            return part
    return "v3.12.1" if ESMINI_LIB else ""


def info() -> dict:
    return {"os": f"{platform.system()} {platform.release()}", "host": socket.gethostname(), "esmini": esmini_version(),
            "esmini_ready": bool(ESMINI_LIB) and Path(ESMINI_LIB).is_file()}


def heartbeat_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            call("/v1/esmini-runner/heartbeat", {"runner_id": RUNNER_ID, "name": RUNNER_NAME, "info": info(), "job_id": current_job}, timeout=10)
        except Exception as exc:
            log(f"heartbeat failed: {exc}")
        stop.wait(5)


def progress(job_id: str, value: float, message: str) -> None:
    try:
        call(f"/v1/esmini-runner/jobs/{job_id}/progress", {"runner_id": RUNNER_ID, "progress": value, "message": message}, timeout=15)
    except Exception as exc:
        log(f"progress failed: {exc}")


def run_level(bundle_path: Path, level: str, out: Path) -> tuple[int, str]:
    env = dict(os.environ, ESMINI_LIB_PATH=ESMINI_LIB, PYTHONIOENCODING="utf-8", PYTHONPATH=str(REPO / "pipeline"))
    command = [PYTHON, "-m", "handoff.rerun_local", str(bundle_path), "--backend", "esmini", "--level", level, "-o", str(out)]
    try:
        done = subprocess.run(command, cwd=str(REPO / "pipeline"), env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=JOB_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return -9, f"{JOB_TIMEOUT_S:.0f}초 안에 끝나지 않아서 멈췄어요"
    tail = (done.stdout + done.stderr).strip().splitlines()[-8:]
    return done.returncode, "\n".join(tail)


def run_job(claimed: dict) -> None:
    global current_job
    job, bundle = claimed["job"], claimed["bundle"]
    job_id = job["id"]
    current_job = job_id
    folder = WORK / job_id
    folder.mkdir(parents=True, exist_ok=True)
    bundle_path = folder / "bundle.json"
    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
    started = time.time()
    try:
        if not (ESMINI_LIB and Path(ESMINI_LIB).is_file()):
            raise FileNotFoundError(f"esmini 라이브러리를 찾지 못했어요 (ESMINI_LIB_PATH={ESMINI_LIB or '비어 있음'})")
        runs = {}
        levels = claimed.get("levels") or ["local", "sil"]
        for i, level in enumerate(levels):
            progress(job_id, 0.1 + 0.4 * i, f"esmini {esmini_version()}로 {LEVEL_KO[level]} 실행 중 · {job['scenario']} 값 {bundle['parameter_value']} · seed {bundle['seed']} · 코드 {bundle['code_sha']}")
            out = folder / f"{level}.json"
            code, tail = run_level(bundle_path, level, out)
            if code != 0 or not out.is_file():
                last = tail.splitlines()[-1] if tail else f"종료 코드 {code}"
                raise RuntimeError(f"{LEVEL_KO[level]} esmini 실행이 실패했어요: {last[:400]}")
            runs[level] = json.loads(out.read_text(encoding="utf-8"))
            r = runs[level]
            said = f"FAIL {r['contact_s']}초 충돌" if r["verdict"] == "FAIL" else f"PASS 최소 간격 {r['min_gap_m']} m"
            progress(job_id, 0.45 + 0.4 * i, f"{LEVEL_KO[level]}: {said}")
        progress(job_id, 0.92, f"실행 끝({time.time() - started:.1f}초) · 결과 올리는 중")
        done = call(f"/v1/esmini-runner/jobs/{job_id}/result", {"runner_id": RUNNER_ID, "runs": runs, "info": info()}, timeout=60)
        log(f"[{job_id}] {done.get('state')}: {done.get('message')}")
    except Exception as exc:
        reason = str(exc) if isinstance(exc, (RuntimeError, FileNotFoundError)) else f"실행기 오류: {type(exc).__name__}: {str(exc)[:400]}"
        log(traceback.format_exc())
        try:
            call(f"/v1/esmini-runner/jobs/{job_id}/fail", {"runner_id": RUNNER_ID, "reason": reason})
        except Exception as again:
            log(f"could not report the failure: {again}")
    finally:
        current_job = None
        shutil.rmtree(folder, ignore_errors=True)


def main() -> int:
    if not TOKEN:
        print("HANDOFF_RUNNER_TOKEN is not set (runner/esmini.env.local or the environment)", file=sys.stderr)
        return 2
    WORK.mkdir(parents=True, exist_ok=True)
    log(f"esmini runner {RUNNER_ID} -> {API} · esmini {ESMINI_LIB or '(not set)'} · python {PYTHON}")
    stop = threading.Event()
    threading.Thread(target=heartbeat_loop, args=(stop,), daemon=True).start()
    try:
        while True:
            try:
                claimed = call("/v1/esmini-runner/claim", {"runner_id": RUNNER_ID, "name": RUNNER_NAME, "info": info()})["claimed"]
            except Exception as exc:
                log(f"claim failed: {exc}")
                time.sleep(POLL_S * 3)
                continue
            if claimed:
                log(f"[{claimed['job']['id']}] claimed: {claimed['job'].get('label')}")
                run_job(claimed)
            else:
                time.sleep(POLL_S)
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()


if __name__ == "__main__":
    raise SystemExit(main())
