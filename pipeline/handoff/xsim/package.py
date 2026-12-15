"""Zip packages for the cross-simulator scenarios.

dev_zip      what the test team hands the development team at the start: v1 controller + esmini scenario + runner.
             It runs and PASSes in plain esmini on the developer's PC.
capsule_zip  after a CARLA run failed: the same, plus capsule.json with what CARLA revealed, derived from that run:
             curve_evasive  a dynamic bicycle fitted to the CARLA trajectory (handoff.xsim.fit.fit_lateral)
             sensor_race    the recorded sensor-frame staleness of the failing CARLA run, its motion before braking and a brake
                            model fitted to it (handoff.xsim.fit.capture_race). A replay of observed CARLA timing, not random injection.
             The same failure then reproduces in esmini on the developer's PC, and the fix can be checked there before CARLA.
"""

from __future__ import annotations

import ast
import io
import json
import zipfile
from pathlib import Path

from handoff.xsim import scenarios as S
from handoff.xsim.opendrive import xodr, xosc

HERE = Path(__file__).resolve().parent
FILES = ("__init__.py", "common.py", "scenarios.py", "esmini_host.py", "opendrive.py")


def esmini_state_source() -> str:
    """The platform's esmini object-state struct, copied as text (sil-failure-platform is only read)."""
    from handoff import sandbox

    src = (sandbox.PLATFORM / "adapters" / "esmini_adapter.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "EsminiObjectState")
    return "import ctypes\n\n\n" + ast.get_source_segment(src, node) + "\n"


def make_capsule(run: dict, *, job_id: str | None = None) -> dict:
    from handoff.xsim.fit import capture_race, fit_lateral

    key = run["scenario"]
    sc = S.build(key, run.get("value"))
    summary = {k: run.get(k) for k in ("verdict", "contact_s", "fail_reason", "min_gap_m", "brake_request_s", "simulator")}
    summary["recording"] = run.get("recording")
    cap = {"scenario": key, "value": sc.value, "job_id": job_id, "carla": summary, "derived_from": "this CARLA run (no hand-set values)"}
    if key == "curve_evasive":
        vehicle, info = fit_lateral(run, sc.road())
        cap["vehicle"], cap["fit"] = vehicle.to_dict(), info
        cap["explain"] = ("CARLA 실행 기록(조향각, 속도, 횡 위치, 요레이트)에 동역학 자전거 모델의 코너링 강성, 조향 이득, 그립을 맞췄어요. "
                          "질량, 관성, 축 위치, 최대 조향각은 CARLA 차량 물리 설정 값 그대로예요.")
    else:
        cap["race"] = capture_race(run)
        reps = (run.get("xsim") or {}).get("repeats") or {}
        cap["repeats"] = {k: reps.get(k) for k in ("n", "fail", "pass", "disagreement_rate", "label")}
        cap["explain"] = ("CARLA 실패 실행에서 컨트롤러가 센서를 읽을 때마다 받은 값이 몇 프레임 전 것이었는지(센서 콜백 스레드 도착 순서)를 그대로 재생해요. "
                          "제동 전 움직임은 CARLA 기록 그대로, 제동은 그 기록에 맞춘 브레이크 응답 모델이에요. 무작위로 넣은 지연이 아니에요.")
    return cap


def _readme(key: str, sc, capsule: dict | None, label: str) -> str:
    title = sc.title
    common = f"""# {title}

{label}

## 돌리는 법
- 윈도우: `powershell -ExecutionPolicy Bypass -File .\\run_windows.ps1` (esmini v3.12.1을 처음 한 번 공식 GitHub에서 받아요)
  - esmini 창으로 보기: `-Window` · 고친 파일로: `-Code my_fix.py`
- 맥·리눅스: `./run.sh` (또는 `./run.sh my_fix.py --window`)
- 파이썬 3.9 이상, 표준 라이브러리만 써요.

## 들어 있는 것
- `controller.py` 개발팀 컨트롤러 (class Controller, step(obs) -> steer_rad, accel)
- `scenario/{key}.xosc`, `scenario/{key}.xodr` esmini 시나리오와 도로 (esmini만으로도 열 수 있어요)
- `handoff/xsim/` 실행기 (서버와 같은 코드), `run_local.py`
"""
    if capsule is None:
        return common + """
## 기대 결과
보통 로컬 조건(운동학 차량 모델, 센서 값이 항상 이번 틱 것)에서 PASS가 나와요. 이 zip을 그대로 사이트의 "1. 코드 인계"에 올리면
테스트팀 CARLA(실제 차량 물리, 실제 센서 스레드)에서 돌려요.
"""
    carla = capsule["carla"]
    what = (f"CARLA {carla.get('simulator')}: {carla.get('verdict')} · {carla.get('contact_s')}초 {carla.get('fail_reason') or ''}")
    if key == "curve_evasive":
        v, fit = capsule["vehicle"], capsule["fit"]
        extra = f"""
## CARLA에서 드러난 것 → 이 패키지에 넣은 것
- {what}
- `capsule.json`의 `vehicle`: CARLA 실행 기록에 맞춘 동역학 자전거 모델 (코너링 강성 앞 {v['c_front']:.0f} / 뒤 {v['c_rear']:.0f} N/rad,
  조향 이득 {v['steer_gain']:.3f}, 그립 {v['mu']:.3f}; 질량 {v['mass']:.0f} kg, 관성, 축 위치는 CARLA 값). 맞춤 오차(RMS) {fit['rms_before']} → {fit['rms_after']}.
- `run_local.py`는 두 조건으로 돌려요: 보통 로컬(PASS) / CARLA 조건 재현(같은 실패가 esmini에서도 나와요).
- 고친 코드가 CARLA 조건 재현에서 PASS하면 사이트에 다시 올려 실제 CARLA로 확인하세요.

한계: 이 모델은 CARLA PhysX 차량을 근사한 것이에요. 로컬 PASS가 CARLA PASS를 보장하지 않아서 마지막 판정은 CARLA로 해요.
"""
    else:
        r = capsule["race"]
        rep = capsule.get("repeats") or {}
        extra = f"""
## CARLA에서 드러난 것 → 이 패키지에 넣은 것
- {what}
- CARLA는 센서 데이터를 별도 콜백 스레드로 보내요. 실패한 실행에서 컨트롤러가 `sensor.latest()`로 읽은 값이 이번 틱 것이 아니었던 횟수: {r['carla'].get('stale_reads')}번.
- `capsule.json`의 `race.sensor_lags`: 틱마다 읽은 값이 몇 프레임 늦었는지 (CARLA 기록 그대로 재생, 무작위 아님)
- `race.track`: 제동 전까지 CARLA 차의 실제 움직임, `race.longitudinal`: CARLA 기록에 맞춘 브레이크 응답 (지연 {r['longitudinal']['brake_dead_s']} s,
  시정수 {r['longitudinal']['brake_tau_s']} s, 최대 감속 {r['longitudinal']['max_decel']} m/s²)
- 같은 조건 반복 실행(CARLA): {rep.get('n')}번 중 {rep.get('fail')}번 FAIL (판정 불일치율 {rep.get('disagreement_rate')})
- `run_local.py`: 보통 로컬(PASS) / CARLA 조건 재현(같은 실패가 esmini에서도 나와요).

한계: 재생하는 것은 관찰된 한 번의 타이밍이에요. CARLA에서는 실행마다 타이밍이 달라질 수 있어서, 고친 코드는 반복 실행으로 확인해요.
"""
    return common + extra


def build_zip(key: str, value: float | None, controller: str, *, capsule: dict | None = None, label: str = "", root: str | None = None) -> bytes:
    sc = S.build(key, value)
    road = sc.road()
    buf = io.BytesIO()
    root = root or (f"xsim_{key}" + ("_capsule" if capsule else "_dev"))
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{root}/handoff/__init__.py", "")
        for f in FILES:
            z.writestr(f"{root}/handoff/xsim/{f}", (HERE / f).read_text(encoding="utf-8"))
        z.writestr(f"{root}/handoff/xsim/_esmini_state.py", esmini_state_source())
        if sc.road_file:
            z.writestr(f"{root}/handoff/xsim/roads/{sc.road_file}", (HERE / "roads" / sc.road_file).read_text(encoding="utf-8"))
        z.writestr(f"{root}/scenario/{key}.xodr", xodr(road))
        z.writestr(f"{root}/scenario/{key}.xosc", xosc(sc, road, f"{key}.xodr"))
        z.writestr(f"{root}/controller.py", controller)
        for f in ("run_local.py", "run_windows.ps1", "run.sh"):
            text = (HERE / "pkg_template" / f).read_text(encoding="utf-8")
            if f.endswith(".ps1"):
                text = "\ufeff" + text.replace("\r\n", "\n").replace("\n", "\r\n")  # Windows PowerShell 5.1 reads UTF-8 only with a BOM
            z.writestr(f"{root}/{f}", text)
        z.writestr(f"{root}/package.json", json.dumps({"scenario": key, "value": sc.value, "title": sc.title, "value_label": sc.value_label,
                                                       "label": label, "kind": sc.kind}, ensure_ascii=False, indent=1))
        if capsule is not None:
            z.writestr(f"{root}/capsule.json", json.dumps(capsule, ensure_ascii=False, indent=1))
        z.writestr(f"{root}/README.md", _readme(key, sc, capsule, label))
    return buf.getvalue()
