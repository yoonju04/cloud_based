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
KIND_TEXT = {"dynamics": "차량 동역학 모델 차이 (esmini/로컬: 운동학 자전거 모델, CARLA: PhysX 타이어)",
             "nondeterminism": "센서 스레드 타이밍 (로컬: 항상 이번 틱 값, CARLA: 센서 콜백 스레드가 따로 전달)"}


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


def expected_frames(key: str, value) -> int:
    from handoff.xsim.common import DT_S

    return round(S.build(key, value).duration_s / DT_S) * JOB_REPEATS.get(key, 1)


def _verdict(r: dict) -> str:
    if r.get("verdict") == "FAIL":
        return f"FAIL {r.get('contact_s')}초 {r.get('fail_reason') or '충돌'}"
    return f"PASS 최소 간격 {r.get('min_gap_m')} m"


def summary(run: dict) -> dict:
    """Internal numbers of an xsim run (used for the analysis lines and details())."""
    x = run.get("xsim") or {}
    reps = x.get("repeats") or {}
    sc = S.build(run["scenario"], run.get("value"))
    return {"key": run["scenario"], "kind": sc.kind, "kind_text": KIND_TEXT.get(sc.kind), "fail_reason": run.get("fail_reason"),
            "max_lateral_accel_mps2": x.get("max_lateral_accel_mps2"), "stale_reads": x.get("stale_reads"), "stop_gap_m": x.get("stop_gap_m"),
            "featured_rep": x.get("featured_rep"), "repeats": reps or None}


def _metric(label: str, value, unit: str = "") -> dict | None:
    return None if value is None else {"label": label, "value": value, "unit": unit}


def details(run: dict) -> dict:
    """The generic result block the web renders for any scenario: fail type and reason, metrics, optional repeats table."""
    s = summary(run)
    metrics = [m for m in (_metric("실패 유형", s["kind_text"]), _metric("최대 횡가속도", s["max_lateral_accel_mps2"], "m/s²"),
                           _metric("이번 틱이 아닌 센서 값을 읽은 횟수", s["stale_reads"], "번"), _metric("정지 위치 앞차까지", s["stop_gap_m"], "m")) if m]
    out = {"fail_reason": run.get("fail_reason"), "metrics": metrics, "repeats": None,
           "local_package": {"create": True, "label": "로컬 재현 패키지 (이 CARLA 실행에서 뽑은 조건으로 esmini에서도 같은 실패)"}}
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


def analysis(job: dict, run: dict, r: dict) -> list[str]:
    rec = run.get("recording") or {}
    s = summary(run)
    out = [f"실제 CARLA {rec.get('server_version', '')} {str(rec.get('town', '')).split('/')[-1]} · 동기 모드 dt 0.05 s · 젖은 노면 0.8 g · "
           f"{S.build(job['scenario'], job['value']).title} · 시뮬레이션 {r['ticks']}틱",
           "판정 " + _verdict(run), "실패 유형: " + (s["kind_text"] or s["kind"])]
    if s["key"] == "curve_evasive" and s["max_lateral_accel_mps2"] is not None:
        out.append(f"최대 횡가속도 {s['max_lateral_accel_mps2']} m/s² (마른 노면 기준 8 m/s² 이상이면 타이어 그립 한계 근처)")
    if s["key"] == "sensor_race":
        if s["stale_reads"] is not None:
            out.append(f"센서 읽기: sensor.latest()가 이번 틱이 아닌 값을 돌려준 횟수 {s['stale_reads']}번 (CARLA 센서 콜백 스레드 도착 시점, 대표 실행 기준)")
        rp = s["repeats"]
        if rp and rp.get("n"):
            sp = rp.get("spread") or {}
            out.append(f"{rp['label']}: {round(100 * rp['disagreement_rate'], 1)}% ({rp['n']}번 중 FAIL {rp['fail']}번, PASS {rp['pass']}번) · "
                       f"최소 간격 차이 {sp.get('min_gap_spread_cm')} cm · 위치 차이 최대 {sp.get('max_ds_vs_run1_cm')} cm")
    p = job.get("predicted")
    if p:
        same = "같은 판정이에요" if p["verdict"] == r["verdict"] else "판정이 달라요. 로컬에서 안 보이던 차이가 CARLA에서 드러났어요"
        out.append(f"로컬(Python, 운동학 모델·항상 최신 센서) 예측: {_verdict(p)} → 실제 CARLA: {_verdict(run)} ({same})")
    if r["verdict"] == "FAIL":
        out.append("다음: '로컬 재현 패키지 만들기'를 누르면 이 CARLA 실행에서 뽑은 조건으로 esmini에서도 같은 실패가 나는 패키지를 만들어요")
    return out


def capsule(services, tenant: str, job: dict) -> dict:
    from handoff.xsim.package import make_capsule

    run = json.loads(services.objects.get_bytes(f"{tenant}/carla_jobs/{job['id']}/run.json"))
    cap = make_capsule(run, job_id=job["id"])
    cap["code_sha"], cap["filename"] = job["code_sha"], job.get("filename")
    services.objects.put_bytes(f"{tenant}/carla_jobs/{job['id']}/capsule.json", json.dumps(cap, ensure_ascii=False).encode(), "application/json")
    return cap


def capsule_view(cap: dict) -> dict:
    out = {"explain": cap.get("explain"), "derived_from": cap.get("derived_from"), "carla": cap.get("carla")}
    if "vehicle" in cap:
        v = cap["vehicle"]
        out["vehicle"] = {k: v.get(k) for k in ("mass", "c_front", "c_rear", "steer_gain", "mu", "source")}
        out["fit"] = cap.get("fit")
    if "race" in cap:
        r = cap["race"]
        lags = r.get("sensor_lags") or []
        out["race"] = {"reads": len(lags), "stale_reads": sum(1 for x in lags if x), "longitudinal": r.get("longitudinal"), "gap0_m": r.get("gap0_m")}
        out["repeats"] = cap.get("repeats")
    return out


def capsule_lines(v: dict) -> list[str]:
    out = [v.get("explain") or ""]
    if v.get("vehicle") and v.get("fit"):
        x, f = v["vehicle"], v["fit"]
        out.append(f"코너링 강성 앞 {round(x['c_front'])} / 뒤 {round(x['c_rear'])} N/rad · 조향 이득 {x['steer_gain']:.3f} · 그립 {x['mu']:.3f} · 맞춤 오차 {f['rms_before']} → {f['rms_after']}")
    if v.get("race"):
        r = v["race"]
        lo = r.get("longitudinal") or {}
        out.append(f"재생할 센서 타이밍: {r['reads']}번 읽기 중 {r['stale_reads']}번 늦은 값 (CARLA 기록 그대로, 무작위 아님) · 브레이크 지연 {lo.get('brake_dead_s')} s, "
                   f"시정수 {lo.get('brake_tau_s')} s, 최대 감속 {lo.get('max_decel')} m/s²")
    return [x for x in out if x]


def package(services, tenant: str, job: dict) -> tuple[str, bytes]:
    from handoff.xsim.package import build_zip

    key = f"{tenant}/carla_jobs/{job['id']}/capsule.json"
    cap = json.loads(services.objects.get_bytes(key)) if services.objects.exists(key) else capsule(services, tenant, job)
    source = (job.get("overrides") or {}).get(path_of(job["scenario"])) or S.demo_source(job["scenario"], "v1")
    name = f"xsim_{job['scenario']}_capsule_{job['id']}.zip"
    return name, build_zip(job["scenario"], job["value"], source, capsule=cap, label=f"CARLA 작업 {job['id']} · {job.get('filename') or 'controller.py'}")
