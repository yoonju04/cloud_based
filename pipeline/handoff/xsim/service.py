"""Server side of the cross-simulator scenarios (handoff.xsim) for the CARLA job queue (handoff.carla_jobs).

코드 인계 with a scene "xsim:<key>": the developer's controller.py (or .ipynb) is checked, predicted in the local Python world
(kinematic bicycle, fresh sensor), and queued for the CARLA runner like any handover. After the CARLA run:
* the job panel shows why it failed and, for sensor_race, the repeat table ("같은 조건 반복 실행 시 판정 불일치율");
* "로컬 재현 패키지" turns that run into a capsule (handoff.xsim.package.make_capsule) and a zip that reproduces the same
  failure in esmini on the developer's PC.
"""

from __future__ import annotations

import json

from handoff.xsim import scenarios as S

PREFIX = "xsim:"
JOB_REPEATS = {"sensor_race": 8}  # repetitions per CARLA job; 8 x ~30-70 s fits the runner's 900 s job limit
KIND_TEXT = {"dynamics": "차량 동역학 모델 차이 (esmini/로컬: 운동학 자전거 모델, CARLA: PhysX 타이어)",
             "timing": "센서 스레드 타이밍 (로컬: 항상 이번 틱 값, CARLA: 센서 콜백 스레드가 따로 전달)"}


def key_of(run_id: str) -> str | None:
    if run_id.startswith(PREFIX) and S.is_xsim(run_id[len(PREFIX):]):
        return run_id[len(PREFIX):]
    return None


def path_of(key: str) -> str:
    return f"xsim/{key}/controller.py"


def scenes() -> list[dict]:
    out = []
    for key in S.BUILDERS:
        sc = S.build(key, None)
        out.append({"run_id": PREFIX + key, "scenario": key, "seed": 0, "simulator": "carla", "xsim": True, "title": sc.title,
                    "kind": sc.kind, "kind_text": KIND_TEXT.get(sc.kind, sc.kind), "value": sc.value, "value_label": sc.value_label,
                    "repeats": JOB_REPEATS.get(key, 1)})
    return out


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
    """What the job panel shows for an xsim run (kept in the job row)."""
    x = run.get("xsim") or {}
    reps = x.get("repeats") or {}
    rows = []
    for q in reps.get("runs") or []:
        lags = q.get("sensor_lags") or []
        rows.append({k: q.get(k) for k in ("rep", "verdict", "contact_s", "fail_reason", "min_gap_m", "stop_gap_m", "brake_request_s", "stale_reads", "wall_s")}
                    | {"reads": len(lags), "max_lag": max(lags) if lags else None,
                       "gpu_pct": ((q.get("load") or {}).get("gpu_util_pct") or {}).get("mean"),
                       "cpu_pct": ((q.get("load") or {}).get("cpu_pct") or {}).get("mean")})
    sc = S.build(run["scenario"], run.get("value"))
    return {"key": run["scenario"], "kind": sc.kind, "kind_text": KIND_TEXT.get(sc.kind), "fail_reason": run.get("fail_reason"),
            "max_lateral_accel_mps2": x.get("max_lateral_accel_mps2"), "stale_reads": x.get("stale_reads"), "stop_gap_m": x.get("stop_gap_m"),
            "featured_rep": x.get("featured_rep"),
            "repeats": {k: reps.get(k) for k in ("n", "fail", "pass", "fail_rate", "disagreement_rate", "label", "spread", "settings")} | {"runs": rows}
            if reps else None}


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


def package(services, tenant: str, job: dict) -> tuple[str, bytes]:
    from handoff.xsim.package import build_zip

    key = f"{tenant}/carla_jobs/{job['id']}/capsule.json"
    cap = json.loads(services.objects.get_bytes(key)) if services.objects.exists(key) else capsule(services, tenant, job)
    source = (job.get("overrides") or {}).get(path_of(job["scenario"])) or S.demo_source(job["scenario"], "v1")
    name = f"xsim_{job['scenario']}_capsule_{job['id']}.zip"
    return name, build_zip(job["scenario"], job["value"], source, capsule=cap, label=f"CARLA 작업 {job['id']} · {job.get('filename') or 'controller.py'}")


def dev_package(key: str) -> tuple[str, bytes]:
    from handoff.xsim.package import build_zip

    return f"xsim_{key}_dev.zip", build_zip(key, None, S.demo_source(key, "v1"), label="개발팀 v1 코드 + esmini 시나리오 (보통 로컬 조건)")
