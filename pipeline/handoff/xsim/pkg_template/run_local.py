"""로컬 실행: 개발팀 PC의 esmini에서 컨트롤러를 돌린다 (handoff xsim 패키지).

    python run_local.py                      controller.py를 esmini로 (창 없이)
    python run_local.py my_fix.py --window   다른 파일을, esmini 창을 띄워서
    python run_local.py --mode plain         보통 로컬 조건만 (운동학 모델, 센서 동기)
    python run_local.py --mode carla         CARLA에서 드러난 차이를 넣은 조건만 (capsule.json이 있을 때)

run_windows.ps1 / run.sh가 esmini v3.12.1을 받아서 이 파일을 불러요.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from handoff.xsim import scenarios as S  # noqa: E402


def line(r: dict) -> str:
    if r["verdict"] == "FAIL":
        return f"FAIL — {r['contact_s']}초 {r['fail_reason']}"
    extra = f", 정지 위치 앞차까지 {r['xsim'].get('stop_gap_m')} m" if r["xsim"].get("stop_gap_m") is not None else ""
    return f"PASS — 최소 간격 {r['min_gap_m']} m{extra}"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("controller", nargs="?", default="controller.py")
    p.add_argument("--esmini", default=os.environ.get("ESMINI_LIB_PATH", ""))
    p.add_argument("--mode", choices=("auto", "plain", "carla"), default="auto")
    p.add_argument("--window", action="store_true")
    p.add_argument("--python-only", action="store_true", help="esmini 없이 같은 계산만 (확인용)")
    args = p.parse_args()
    meta = json.loads((HERE / "package.json").read_text(encoding="utf-8"))
    capsule = json.loads((HERE / "capsule.json").read_text(encoding="utf-8")) if (HERE / "capsule.json").is_file() else None
    if args.esmini:
        os.environ["ESMINI_LIB_PATH"] = args.esmini
    backend = "python" if args.python_only else "esmini"
    path = Path(args.controller) if Path(args.controller).is_absolute() else HERE / args.controller
    src = path.read_text(encoding="utf-8")
    key, value = meta["scenario"], meta["value"]
    modes = ["plain", "carla"] if args.mode == "auto" else [args.mode]
    if "carla" in modes and capsule is None:
        modes.remove("carla")
        if args.mode == "carla":
            print("capsule.json이 없어서 CARLA 조건으로 돌릴 수 없어요 (케이스에서 받은 패키지에만 있어요).")
            return 2
    print(f"시나리오: {meta['title']} ({meta['value_label']} {value}) · 코드: {args.controller}")
    out = {}
    for mode in modes:
        if mode == "plain":
            r = S.run_local(key, value, src, backend=backend, viewer=args.window, code_label=args.controller)
            label = "보통 로컬 조건 (운동학 모델, 센서 값이 항상 이번 틱 것)"
        elif key == "curve_evasive":
            r = S.run_local(key, value, src, backend=backend, ego_model="dynamic", vehicle=capsule["vehicle"], viewer=args.window, code_label=args.controller)
            label = "CARLA 조건 재현 (CARLA 실행 기록에 맞춘 동역학 자전거 모델: 타이어 미끄러짐·그립 한계)"
        else:
            c = capsule["race"]
            r = S.run_local(key, value, src, backend=backend, longitudinal=c["longitudinal"], track=c["track"], gap0_m=c["gap0_m"],
                            lags=c["sensor_lags"], viewer=args.window, code_label=args.controller)
            label = "CARLA 조건 재현 (CARLA에서 기록한 센서 프레임 도착 순서 재생 + CARLA 브레이크 응답)"
        out[mode] = r
        print(f"  [{label}] {r['simulator']}: {line(r)}")
    (HERE / "results").mkdir(exist_ok=True)
    stem = Path(args.controller).stem
    (HERE / "results" / f"{stem}.json").write_text(json.dumps({m: {k: v for k, v in r.items() if k != "ticks"} for m, r in out.items()}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"결과 파일: results/{stem}.json")
    return 0 if all(r["verdict"] == "PASS" for r in out.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
