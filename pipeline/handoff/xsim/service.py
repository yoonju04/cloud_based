"""Server side of the cross-simulator scenarios (handoff.xsim) for the CARLA job queue (handoff.carla_jobs).

코드 인계 with a zip that carries its own scenario (package.json + controller.py + .xosc/.xodr): the controller is checked, predicted in the local Python world
(kinematic bicycle, fresh sensor), and queued for the CARLA runner like any handover. After the CARLA run:
* the job panel shows why it failed and, for sensor_race, the repeat table ("같은 조건 반복 실행 시 판정 불일치율");
* "로컬 재현 패키지" turns that run into a capsule (handoff.xsim.package.make_capsule) and a zip that reproduces the same
  failure in esmini on the developer's PC.
"""

from __future__ import annotations

import json

from handoff.xsim import scenarios as S

JOB_REPEATS = {"sensor_race": 8}  # repetitions per CARLA job; 8 x ~30-70 s fits the runner's 900 s job limit


def path_of(key: str) -> str:
    return f"xsim/{key}/controller.py"


def read_controller(filename: str, content: str) -> tuple[str, str, str]:
    from handoff.upload import UploadError, read_upload

    name, kind, chunks = read_upload(filename, content)
    source = "\n\n".join(c["source"] for c in chunks)
    try:
        S.load_controller(source)
    except SyntaxError as exc:
        raise UploadError(f"{name}을 파이썬으로 읽을 수 없어요 ({exc.msg}, {exc.lineno}번째 줄)") from None
    except Exception as exc:
        raise UploadError(f"{name}: {exc}") from None
    return name, kind, source


def handover_extra(key: str, name: str, kind: str, source: str) -> dict:
    from handoff import upload

    base = S.demo_source(key, "v1")
    try:
        r = S.run_local(key, None, source, backend="python", code_label=name)
        predicted = {k: r.get(k) for k in ("verdict", "contact_s", "contact_speed_mps", "min_gap_m", "brake_request_s")}
    except Exception:
        predicted = None
    same = source.strip() == base.strip()
    changed = [] if same else [{"path": "controller.py", "constants": upload.constants_changed(base, source), "symbols": upload.changed_symbols(base, source)}]
    return {"filename": name, "kind": kind, "changed": changed, "predicted": predicted, "baseline": same, "xsim_key": key,
            "repeats": JOB_REPEATS.get(key, 1), "label": name}


def local_run(job: dict) -> dict:
    source = (job.get("overrides") or {}).get(path_of(job["scenario"])) or S.demo_source(job["scenario"], "v1")
    return S.run_local(job["scenario"], job.get("value"), source, backend="python", seed=int(job.get("seed") or 0), code_label=job.get("filename") or "")


def expected_frames(key: str, value) -> int:
    from handoff.xsim.common import DT_S

    return round(S.build(key, value).duration_s / DT_S) * JOB_REPEATS.get(key, 1)


def summary(run: dict) -> dict:
    """Internal numbers of an xsim run (used for the analysis lines and details())."""
    x = run.get("xsim") or {}
    reps = x.get("repeats") or {}
    sc = S.build(run["scenario"], run.get("value"))
    return {"key": run["scenario"], "kind": sc.kind, "fail_reason": run.get("fail_reason"),
            "max_lateral_accel_mps2": x.get("max_lateral_accel_mps2"), "stale_reads": x.get("stale_reads"), "stop_gap_m": x.get("stop_gap_m"),
            "featured_rep": x.get("featured_rep"), "repeats": reps or None}


def _metric(label: str, value, unit: str = "") -> dict | None:
    return None if value is None else {"label": label, "value": value, "unit": unit}


def details(run: dict) -> dict:
    """The generic result block the web renders for any scenario: fail type and reason, metrics, optional repeats table."""
    s = summary(run)
    out = {"fail_reason": run.get("fail_reason"), "metrics": [], "repeats": None, "local_package": None}
    reps = s["repeats"]
    if reps and (reps.get("n") or 0) > 1:
        cols = [("verdict", "판정", ""), ("contact_s", "충돌", "초"), ("min_gap_m", "최소 간격", "m"), ("brake_request_s", "제동 요청", "초"),
                ("stale_reads", "늦은 센서 읽기", "번"), ("gpu_pct", "GPU", "%"), ("cpu_pct", "CPU", "%"), ("wall_s", "실행", "초")]
        rows = []
        for q in reps.get("runs") or []:
            load = q.get("load") or {}
            row = {k: q.get(k) for k in ("verdict", "contact_s", "min_gap_m", "brake_request_s", "stale_reads", "wall_s")}
            row.update(rep=q.get("rep"), gpu_pct=(load.get("gpu_util_pct") or {}).get("mean"), cpu_pct=(load.get("cpu_pct") or {}).get("mean"))
            rows.append(row)
        sp = reps.get("spread") or {}
        out["repeats"] = {"label": reps.get("label"), "n": reps.get("n"), "fail": reps.get("fail"), "pass": reps.get("pass"),
                          "disagreement_rate": reps.get("disagreement_rate"), "featured": s["featured_rep"],
                          "columns": [{"key": k, "label": l, "unit": u} for k, l, u in cols], "rows": rows,
                          "spread": [m for m in (_metric("최소 간격 차이", sp.get("min_gap_spread_cm"), "cm"),
                                                 _metric("위치 차이 최대 (1번 실행 대비)", sp.get("max_ds_vs_run1_cm"), "cm"),
                                                 _metric("끝 위치 차이", sp.get("final_s_spread_cm"), "cm")) if m],
                          "note": "같은 코드·맵·출발 위치, 동기 모드 dt 0.05 s, 자동 주행 차·난수 없음. 실행별 원인은 단정하지 않고 읽은 센서 값의 지연과 PC 부하만 기록해요."}
    return out


def read_zip(blob: bytes) -> tuple[str, str, str]:
    """An uploaded zip that carries its own scenario: package.json names a registered scenario, controller.py is the code."""
    import io
    import zipfile

    from handoff.upload import UploadError

    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        raise UploadError("zip 파일을 열 수 없어요") from None
    names = z.namelist()
    pkg = next((n for n in names if n.split("/")[-1] == "package.json" and n.count("/") <= 1), None)
    if pkg is None:
        raise UploadError("zip 안에 package.json(시나리오 정보)이 없어요")
    root = pkg[: -len("package.json")]
    try:
        key = json.loads(z.read(pkg)).get("scenario")
    except ValueError:
        raise UploadError("package.json을 읽을 수 없어요") from None
    if not S.is_xsim(key):
        raise UploadError(f"서버에 등록되지 않은 시나리오예요 ({key})")
    if root + "controller.py" not in names:
        raise UploadError("zip 안에 controller.py가 없어요")
    name, kind, source = read_controller("controller.py", z.read(root + "controller.py").decode("utf-8"))
    return key, root.rstrip("/") or "upload", source


def capsule(services, tenant: str, job: dict) -> dict:
    from handoff.xsim.package import make_capsule

    run = json.loads(services.objects.get_bytes(f"{tenant}/carla_jobs/{job['id']}/run.json"))
    cap = make_capsule(run, job_id=job["id"])
    cap["code_sha"], cap["filename"] = job["code_sha"], job.get("filename")
    services.objects.put_bytes(f"{tenant}/carla_jobs/{job['id']}/capsule.json", json.dumps(cap, ensure_ascii=False).encode(), "application/json")
    return cap


def package(services, tenant: str, job: dict, *, source: str | None = None, version: str | None = None) -> tuple[str, bytes]:
    from handoff.xsim.package import build_zip

    key = f"{tenant}/carla_jobs/{job['id']}/capsule.json"
    cap = json.loads(services.objects.get_bytes(key)) if services.objects.exists(key) else capsule(services, tenant, job)
    source = source or (job.get("overrides") or {}).get(path_of(job["scenario"])) or S.demo_source(job["scenario"], "v1")
    name = f"{job['scenario']}_{version or 'v1'}_local_package.zip"
    return name, build_zip(job["scenario"], job["value"], source, capsule=cap, label=f"{version or 'v1'} 코드 · CARLA 실패 실행 {job['id']}에서 뽑은 조건", root=f"{job['scenario']}_{version or 'v1'}_local_package")


def local_video(services, tenant: str, job: dict, *, run: dict | None = None) -> dict | None:
    """The local side's video for a job: the same code in the local Python world, drawn from its trajectory (handoff.xsim.topview).

    Stored like every other recording (handoff.videos: object store / S3 + videos table), level "local", kind "python",
    found again by scenario, value, seed and the job's code_sha. Returns the stored entry (an existing one when already drawn).
    """
    import tempfile
    from pathlib import Path

    from handoff import videos
    from handoff.xsim.common import DT_S
    from handoff.xsim.topview import render

    found = videos.lookup(services, tenant, job["scenario"], job.get("value"), int(job.get("seed") or 0), "local", "python", job["code_sha"])
    if found:
        return found
    run = run or local_run(job)
    sc = S.build(job["scenario"], job.get("value"))
    ticks = run.get("ticks") or []
    meta = {"scenario": job["scenario"], "value": job.get("value"), "seed": int(job.get("seed") or 0), "level": "local", "simulator": run["simulator"],
            "code_sha": job["code_sha"], "fps": round(1 / DT_S), "t0": 0.0, "frames": [{"t": t["t"]} for t in ticks], "duration_s": round(len(ticks) * DT_S, 3),
            "verdict": run.get("verdict"), "contact_s": run.get("contact_s"), "contact_speed_mps": run.get("contact_speed_mps"), "min_gap_m": run.get("min_gap_m"),
            "brake_request_s": run.get("brake_request_s"), "conditions": "local ideal conditions - drawn from the run trajectory",
            "code_label": job.get("filename") or None, "how": None}
    meta = {k: v for k, v in meta.items() if v is not None or k in ("contact_s", "min_gap_m", "brake_request_s", "contact_speed_mps", "value")}
    with tempfile.TemporaryDirectory(prefix="local-video-") as tmp:
        out = render(run, sc.road(), Path(tmp) / "local.mp4", meta=meta)
        mp4 = out.read_bytes()
    slim = {k: v for k, v in run.items() if k != "ticks"}
    return videos.save(services, tenant, mp4=mp4, meta=meta, run={**slim, "ticks": ticks}, source="local_renderer")
