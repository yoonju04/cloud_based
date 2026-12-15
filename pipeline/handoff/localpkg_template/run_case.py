#!/usr/bin/env python3
"""이 케이스를 내 PC의 esmini로 그대로 돌려 보는 실행기 (run.sh / run_windows.ps1가 불러요).

서버와 똑같은 코드(sil/ 폴더: fidelity 실행기 + 이 버전의 autonomy/stack 코드)와 똑같은 장면
(scenarios/*.xosc + .xodr), 똑같은 seed로 돌리고, 서버와 같은 판정(sil_eval.py)으로 PASS/FAIL을 찍어요.

  python run_case.py --esmini esmini/bin/libesminiLib.so            # 화면 없이 (기본)
  python run_case.py --esmini esmini/bin/libesminiLib.so --window   # esmini 창을 띄워서
  python run_case.py --level sil                                    # SIL 조건만
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "sil"))
sys.path.insert(0, str(HERE))

LEVEL_KO = {"local": "로컬 조건 (이상적)", "sil": "SIL 조건 (현실적: 라이다 10 Hz, 노이즈, 브레이크 지연, 노면)"}
LIB_NAMES = ("libesminiLib.so", "esminiLib.dll", "libesminiLib.dylib")


def find_lib(given):
    for candidate in (given, os.environ.get("ESMINI_LIB_PATH")):
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    for name in LIB_NAMES:
        path = HERE / "esmini" / "bin" / name
        if path.is_file():
            return path.resolve()
    return None


def same(a, b):
    def close(x, y, tol):
        return (x is None and y is None) or (x is not None and y is not None and abs(float(x) - float(y)) <= tol)
    return a.get("verdict") == b.get("verdict") and close(a.get("contact_s"), b.get("contact_s"), 1e-6) and close(a.get("min_gap_m"), b.get("min_gap_m"), 0.002)


def main(argv=None):
    parser = argparse.ArgumentParser(description="run this case on esmini and print PASS/FAIL")
    parser.add_argument("--esmini", help="esminiLib 경로 (없으면 ESMINI_LIB_PATH, 그다음 ./esmini/bin)")
    parser.add_argument("--level", choices=("both", "sil", "local"), default="both")
    parser.add_argument("--window", action="store_true", help="esmini 창을 띄워 실제 속도로 보여줘요")
    parser.add_argument("--out", default="results", help="결과 JSON을 저장할 폴더")
    args = parser.parse_args(argv)

    if sys.version_info < (3, 9):
        print("Python 3.9 이상이 필요해요. 지금: " + sys.version.split()[0])
        return 2
    case = json.loads((HERE / "case.json").read_text(encoding="utf-8"))
    lib = find_lib(args.esmini)
    if lib is None:
        print("esmini 라이브러리를 못 찾았어요. run.sh(맥·리눅스) 또는 run_windows.ps1(윈도우)로 실행하면 자동으로 받아요.")
        return 2
    os.environ["ESMINI_LIB_PATH"] = str(lib)

    from fidelity.realism import LOCAL, SIL
    from fidelity.run import run
    from fidelity.scenarios import DT_S, build
    from fidelity.world import EsminiWorld
    from sil_eval import evaluate, line

    xosc = HERE / "scenarios" / (case["scenario"] + ".xosc")
    print(f"케이스 {case['capsule_key']} · {case['title']} · {case['parameter']}={case['parameter_value']} · seed {case['seed']}")
    print(f"코드: {case['label']} (code_sha {case['code_sha']}) · esmini: {lib}")
    out_dir = HERE / args.out
    out_dir.mkdir(exist_ok=True)
    levels = ("local", "sil") if args.level == "both" else (args.level,)
    verdicts = {}
    for level in levels:
        realism = {"local": LOCAL, "sil": SIL}[level]
        scenario = build(case["scenario"], case["parameter_value"])
        world = EsminiWorld(scenario, DT_S, viewer=args.window, xosc=xosc)
        result = run(scenario, realism, "esmini", seed=int(case["seed"]), world=world, viewer=args.window).to_dict()
        kpi = evaluate(result)
        verdicts[level] = kpi["verdict"]
        print(line(level, kpi))
        print("      → " + LEVEL_KO[level] + ": " + ("통과" if kpi["verdict"] == "PASS" else ("충돌" if kpi["collision"] else "조기 제동(우연한 통과)")))
        expected = ((case.get("expected") or {}).get("esmini") or {}).get(level)
        if expected:
            if same(kpi, expected):
                print("      서버 esmini 결과와 같아요 ✔")
            else:
                print(f"      서버 esmini 결과와 달라요 ✘ (서버: {expected.get('verdict')}, 최소 간격 {expected.get('min_gap_m')} m, 충돌 {expected.get('contact_s')})")
        name = f"{case['scenario']}_{case['version_tag']}_{level}_esmini.json"
        (out_dir / name).write_text(json.dumps({"kpi": kpi, "run": result}, ensure_ascii=False), encoding="utf-8")
    overall = "PASS" if all(v == "PASS" for v in verdicts.values()) else "FAIL"
    print(f"RESULT {overall}  (" + ", ".join(f"{k}={v}" for k, v in verdicts.items()) + f")  결과 파일: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
