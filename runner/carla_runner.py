"""CARLA runner: takes CARLA jobs from the handoff API and runs them in a real CARLA server.

Today it runs on the test team's PC (GPU, CARLA 0.9.16). The same file runs unchanged on a Linux GPU
EC2 later: everything machine-specific comes from the environment (see runner/README.md).

Loop: heartbeat every few seconds -> claim the next job -> write that version's code bundle ->
python -m handoff.rerun_local <bundle> --backend carla (real CARLA run, filmed into an MP4) ->
upload the result JSON with the MP4 inside. A CARLA connection failure is retried once; any other
failure is reported so the screen shows 실패 with the reason. No artificial delays anywhere.

Only the Python standard library is used here; rerun_local runs in RUNNER_PYTHON (needs the carla
module, numpy and imageio-ffmpeg or ffmpeg on PATH).
"""

from __future__ import annotations

import json
import os
import platform
import shlex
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
    """KEY=VALUE lines (runner.env.local); values already in the environment win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


env_file(Path(os.environ.get("HANDOFF_RUNNER_ENV", Path(__file__).with_name("runner.env.local"))))

API = os.environ.get("HANDOFF_API", "http://127.0.0.1:8089").rstrip("/")
TOKEN = os.environ.get("HANDOFF_RUNNER_TOKEN", "")
TENANT = os.environ.get("HANDOFF_TENANT", "")
RUNNER_ID = os.environ.get("RUNNER_ID") or f"{socket.gethostname().lower()}-carla"
RUNNER_NAME = os.environ.get("RUNNER_NAME", "사내 PC (GPU)")
CARLA_HOST = os.environ.get("RUNNER_CARLA_HOST", "127.0.0.1")
CARLA_PORT = int(os.environ.get("RUNNER_CARLA_PORT", "2000"))  # not CARLA_PORT: a stale user variable must not leak in
CARLA_TOWN = os.environ.get("RUNNER_CARLA_TOWN", "Town04_Opt")
CARLA_EXE = os.environ.get("CARLA_EXE", "")  # start CARLA when nothing listens (empty: never start it)
CARLA_ARGS = os.environ.get("CARLA_ARGS", "-RenderOffScreen -quality-level=Low")
CARLA_START_TIMEOUT = float(os.environ.get("CARLA_START_TIMEOUT", "240"))
PYTHON = os.environ.get("RUNNER_PYTHON") or sys.executable
WORK = Path(os.environ.get("RUNNER_WORK", REPO / "runner" / "work"))
POLL_S = float(os.environ.get("RUNNER_POLL_S", "2"))
JOB_TIMEOUT_S = float(os.environ.get("RUNNER_JOB_TIMEOUT_S", "900"))
GPU = os.environ.get("RUNNER_GPU", "")

CONNECT_ERRORS = ("time-out of", "timed out", "connection refused", "failed to connect", "rpc::", "connectionreseterror",
                  "forcibly closed", "server is not reachable")

current_job: str | None = None
carla_proc: subprocess.Popen | None = None


def log(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


# ---------------------------------------------------------------- API

def call(path: str, body: dict, timeout: float = 30.0) -> dict:
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"}
    if TENANT:
        headers["X-Tenant"] = TENANT
    request = urllib.request.Request(API + path, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"API {path} -> {exc.code}: {detail}") from None


def info() -> dict:
    return {"os": f"{platform.system()} {platform.release()}", "host": socket.gethostname(), "gpu": GPU, "carla": f"{CARLA_HOST}:{CARLA_PORT}",
            "town": CARLA_TOWN, "carla_up": port_open()}


def heartbeat_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            call("/v1/runner/heartbeat", {"runner_id": RUNNER_ID, "name": RUNNER_NAME, "info": info(), "job_id": current_job}, timeout=10)
        except Exception as exc:
            log(f"heartbeat failed: {exc}")
        stop.wait(5)


def progress(job_id: str, value: float, message: str, *, keep: bool = True) -> None:
    try:
        call(f"/v1/runner/jobs/{job_id}/progress", {"runner_id": RUNNER_ID, "progress": value, "message": message, "log": keep}, timeout=15)
    except Exception as exc:
        log(f"progress failed: {exc}")
    if keep:
        log(f"[{job_id}] {message}")


# ---------------------------------------------------------------- CARLA server

def port_open() -> bool:
    try:
        with socket.create_connection((CARLA_HOST, CARLA_PORT), 1.0):
            return True
    except OSError:
        return False


def start_hidden(command: list[str]) -> subprocess.Popen:
    """Launch without a window. Windows needs creation flags; elsewhere a plain detached process."""
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        startup = subprocess.STARTUPINFO()  # type: ignore[attr-defined]
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW  # type: ignore[attr-defined]
        startup.wShowWindow = 0  # SW_HIDE
        return subprocess.Popen(command, creationflags=flags, startupinfo=startup, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return subprocess.Popen(command, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ensure_carla(job_id: str | None) -> str:
    """Reuse a running CARLA; start one off-screen when CARLA_EXE is set. Returns what happened (Korean)."""
    global carla_proc
    if port_open():
        return f"이미 켜져 있는 CARLA({CARLA_HOST}:{CARLA_PORT})를 그대로 써요"
    if not CARLA_EXE:
        raise ConnectionError(f"CARLA({CARLA_HOST}:{CARLA_PORT})가 꺼져 있고, 자동으로 켤 CARLA_EXE가 설정되지 않았어요")
    if not Path(CARLA_EXE).is_file():
        raise ConnectionError(f"CARLA_EXE 파일이 없어요: {CARLA_EXE}")
    if job_id:
        progress(job_id, 0.05, "CARLA가 꺼져 있어서 화면 없이(-RenderOffScreen) 켜는 중")
    carla_proc = start_hidden([CARLA_EXE, *shlex.split(CARLA_ARGS), f"-carla-rpc-port={CARLA_PORT}"])
    deadline = time.time() + CARLA_START_TIMEOUT
    while time.time() < deadline:
        if port_open():
            time.sleep(15)  # the RPC port opens before the world can answer; wait for the map once
            return f"CARLA를 화면 없이 켰어요 (포트 {CARLA_PORT})"
        if carla_proc.poll() is not None:
            raise ConnectionError(f"CARLA가 켜지자마자 꺼졌어요 (종료 코드 {carla_proc.returncode})")
        time.sleep(2)
    raise ConnectionError(f"CARLA가 {CARLA_START_TIMEOUT:.0f}초 안에 포트 {CARLA_PORT}를 열지 않았어요")


def clean_carla(when: str) -> str:
    """Empty CARLA (handoff.xsim.carla_sweep): no car, sensor or walker of an earlier run is left for the next one.

    Called before every job, after every job (success, failure, timeout) and when the runner starts. Returns a Korean line for the log.
    """
    if not port_open():
        return f"CARLA 비우기({when}): CARLA가 꺼져 있어서 건너뜀"
    env = dict(os.environ, CARLA_HOST=CARLA_HOST, CARLA_PORT=str(CARLA_PORT), PYTHONIOENCODING="utf-8", PYTHONPATH=str(REPO / "pipeline"))
    try:
        done = subprocess.run([PYTHON, "-m", "handoff.xsim.carla_sweep"], cwd=str(REPO / "pipeline"), env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)
        # CARLA's client library prints its own INFO lines after ours, so take the last JSON line
        lines = [x.strip() for x in (done.stdout or "").splitlines() if x.strip().startswith("{")]
        got = json.loads(lines[-1]) if lines else None
    except Exception as exc:  # cleaning must never stop the runner
        return f"CARLA 비우기({when}) 실패: {type(exc).__name__}: {str(exc)[:200]}"
    if got is None:
        tail = ((done.stderr or "") + (done.stdout or "")).strip().splitlines()[-1:] or ["?"]
        return f"CARLA 비우기({when}) 실패: {tail[0][:200]}"
    if got.get("removed"):
        return f"CARLA 비우기({when}): 남은 차 {got.get('vehicle', 0)}대 · 센서 {got.get('sensor', 0)}개 · 보행자 {got.get('walker', 0)}명 정리"
    return f"CARLA 비우기({when}): 남은 차·센서 없음"


# ---------------------------------------------------------------- one job

def run_once(job_id: str, bundle_path: Path, out: Path, work: Path, expected: int, attempt: int) -> tuple[int, str]:
    env = dict(os.environ, CARLA_HOST=CARLA_HOST, CARLA_PORT=str(CARLA_PORT), CARLA_TOWN=CARLA_TOWN, PYTHONIOENCODING="utf-8",
               PYTHONPATH=str(REPO / "pipeline"))
    shutil.rmtree(work, ignore_errors=True)
    command = [PYTHON, "-m", "handoff.rerun_local", str(bundle_path), "--backend", "carla", "--level", "sil", "-o", str(out), "--work-dir", str(work)]
    log_path = out.with_suffix(".log")
    with open(log_path, "w", encoding="utf-8") as sink:
        proc = subprocess.Popen(command, cwd=str(REPO / "pipeline"), env=env, stdout=sink, stderr=subprocess.STDOUT)
        started, last, said_encode = time.time(), 0, False
        while proc.poll() is None:
            if time.time() - started > JOB_TIMEOUT_S:
                proc.kill()
                return -9, f"{JOB_TIMEOUT_S / 60:.0f}분 안에 끝나지 않아서 멈췄어요"
            frames = len(list((work / "frames").glob("*.png"))) if (work / "frames").is_dir() else 0
            if frames > last:
                share = min(1.0, frames / max(expected, 1))
                quarter = int(share * 4) != int(min(1.0, last / max(expected, 1)) * 4)
                progress(job_id, 0.12 + 0.7 * share, f"CARLA 시뮬레이션 {frames}프레임 진행 (최대 {expected}, 충돌·정지 시 일찍 끝나요 · 시도 {attempt})", keep=quarter or last == 0)
                last = frames
            if (work / "frames.json").is_file() and not said_encode:
                progress(job_id, 0.85, "시뮬레이션 끝 · MP4 영상으로 인코딩 중")
                said_encode = True
            time.sleep(1.0)
    tail = log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-12:]
    return proc.returncode, "\n".join(tail)


def run_job(claimed: dict) -> None:
    global current_job
    job, bundle, expected = claimed["job"], claimed["bundle"], claimed["expected_frames"]
    job_id = job["id"]
    current_job = job_id
    folder = WORK / job_id
    folder.mkdir(parents=True, exist_ok=True)
    bundle_path, out = folder / "bundle.json", folder / "result.json"
    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
    what = f"{bundle['capsule_key']} {bundle['version']}" if bundle.get("capsule_key") else (job.get("filename") or "인계 코드")
    started = time.time()
    try:
        for attempt in (1, 2):
            try:
                progress(job_id, 0.04, f"CARLA 서버 확인 · {what} · 코드 {bundle['code_sha']}")
                progress(job_id, 0.08, ensure_carla(job_id))
            except ConnectionError as exc:
                if attempt == 1:
                    progress(job_id, 0.06, f"CARLA 연결 실패, 한 번 더 시도해요: {exc}")
                    time.sleep(5)
                    continue
                raise
            progress(job_id, 0.09, clean_carla("실행 전"))
            progress(job_id, 0.1, f"실제 CARLA에서 실행 시작 ({job['scenario']} 값 {bundle['parameter_value']} · seed {bundle['seed']} · SIL 조건 · {CARLA_TOWN})")
            code, tail = run_once(job_id, bundle_path, out, folder / "work", expected, attempt)
            if code == 0 and out.is_file():
                break
            connection = any(sign in tail.lower() for sign in CONNECT_ERRORS)
            if attempt == 1 and connection:
                progress(job_id, 0.06, "CARLA 연결이 끊겼어요. CARLA를 확인하고 한 번 더 시도해요")
                time.sleep(5)
                continue
            last = tail.splitlines()[-1] if tail else f"종료 코드 {code}"
            reason = ("CARLA에 연결하지 못했어요(2번 시도): " if connection else "CARLA 실행이 실패했어요: ") + last[:400]
            call(f"/v1/runner/jobs/{job_id}/fail", {"runner_id": RUNNER_ID, "reason": reason})
            log(f"[{job_id}] failed: {reason}")
            return
        else:
            raise ConnectionError("CARLA에 2번 연결하지 못했어요")
        run = json.loads(out.read_text(encoding="utf-8"))
        size_kb = len(run.get("handoff_video", {}).get("mp4_base64", "")) * 3 // 4 // 1024
        progress(job_id, 0.92, f"실행 끝({time.time() - started:.0f}초) · 결과와 영상({size_kb} KB) 올리는 중")
        done = call(f"/v1/runner/jobs/{job_id}/result", {"runner_id": RUNNER_ID, "run": run}, timeout=180)
        log(f"[{job_id}] {done.get('state')}: {done.get('message')}")
    except Exception as exc:
        reason = f"실행기 오류: {type(exc).__name__}: {str(exc)[:400]}"
        log(traceback.format_exc())
        try:
            call(f"/v1/runner/jobs/{job_id}/fail", {"runner_id": RUNNER_ID, "reason": reason})
        except Exception as again:
            log(f"could not report the failure: {again}")
    finally:
        current_job = None
        shutil.rmtree(folder / "work", ignore_errors=True)
        log(f"[{job_id}] " + clean_carla("실행 후"))  # success or failure: the next job starts from an empty world


def main() -> int:
    if not TOKEN:
        print("HANDOFF_RUNNER_TOKEN is not set (runner/runner.env.local or the environment)", file=sys.stderr)
        return 2
    WORK.mkdir(parents=True, exist_ok=True)
    log(f"CARLA runner {RUNNER_ID} -> {API} · CARLA {CARLA_HOST}:{CARLA_PORT} {CARLA_TOWN} · python {PYTHON}")
    try:
        log(ensure_carla(None))
        log(clean_carla("실행기 시작"))
    except ConnectionError as exc:
        log(f"CARLA not ready yet: {exc}")
    stop = threading.Event()
    threading.Thread(target=heartbeat_loop, args=(stop,), daemon=True).start()
    try:
        while True:
            try:
                claimed = call("/v1/runner/claim", {"runner_id": RUNNER_ID, "name": RUNNER_NAME, "info": info()})["claimed"]
            except Exception as exc:
                log(f"claim failed: {exc}")
                time.sleep(max(POLL_S, 5))
                continue
            if claimed:
                log(f"claimed {claimed['job']['id']} ({claimed['job']['scenario']}, code {claimed['bundle']['code_sha']})")
                run_job(claimed)
            else:
                time.sleep(POLL_S)
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()


if __name__ == "__main__":
    raise SystemExit(main())
