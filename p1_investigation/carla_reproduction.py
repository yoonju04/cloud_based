"""재현 에이전트 — CARLA에서 난 실패를 개발자 PC의 esmini에서 다시 일으킨다.

The SIL side ran the stack in CARLA (cloud). The developer has no CARLA, so
this agent reruns the same stack closed loop on esmini with the run's own
road, route, start pose and fault, then says whether the failure came back
and how far it moved. It never overrules the CARLA record: a gap is reported
with its likely causes, not hidden.

Tools, in the order the agent uses them:

1. `inspect_run`     — what the capsule's run folder holds; what is missing.
2. `request_inputs`  — if the road or poses are missing, ask SIL for them (A2A).
3. `rerun_on_esmini` — the closed-loop rerun (child process, esmini DLL).
4. `compare`         — switch time and reason, lane offset, pre-fault tracking.
5. `rerun_without_fault` — only when the failure did not come back or moved a
   lot: checks whether the local plant alone already drifts.
6. `rerun_with_tyre_scale` — only when it moved and CARLA ran with scaled tyre
   friction: reruns with the tyre stiffness scaled the same way and checks
   whether the shift shrinks.
7. `explain_gap`     — known CARLA vs esmini differences that fit the numbers.

Deterministic. No LLM call is made here; the step trace is what an LLM
planner would see and could replace.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from carla_capture.esmini_closed_loop import PLANT, load_inputs

TOLERANCE_S = 0.5
REPO = Path(__file__).resolve().parents[1]


@dataclass
class Step:
    tool: str
    summary: str
    detail: dict = field(default_factory=dict)


@dataclass
class CarlaReproduction:
    verdict: str  # reproduced | reproduced_shifted | not_reproduced | blocked
    summary: str
    steps: list[Step]
    comparison: dict = field(default_factory=dict)
    gaps: list[str] = field(default_factory=list)
    requests: list[dict] = field(default_factory=list)
    implementation: str = "esmini closed-loop rerun (rule-based agent)"

    def to_dict(self) -> dict:
        return asdict(self)


class CarlaReproductionAgent:
    def __init__(self, esmini_home: str | Path, runner=None):
        self.home = str(esmini_home)
        self.runner = runner or self._rerun_isolated

    def run(self, run_dir: str | Path, *, failure_time_s: float | None = None) -> CarlaReproduction:
        run_dir = Path(run_dir)
        steps: list[Step] = []

        inputs = load_inputs(run_dir)
        manifest = _read(run_dir / "manifest.json")
        steps.append(Step("inspect_run", _inspect_text(run_dir, inputs, manifest),
                          {"run_id": manifest.get("run_id"), "missing": inputs["missing"]}))
        if inputs["missing"]:
            requests = [_request(name, manifest, failure_time_s) for name in inputs["missing"]]
            steps.append(Step("request_inputs", f"SIL에 {len(requests)}건 요청: " + ", ".join(r["topic"] for r in requests),
                              {"requests": requests}))
            return CarlaReproduction(
                verdict="blocked",
                summary="esmini 재실행에 필요한 " + ", ".join(inputs["missing"]) + "이(가) 캡슐에 없어 재현을 시작하지 않았다. SIL에 요청했다.",
                steps=steps, requests=requests)

        carla = _summarise(inputs["ticks"], manifest)
        rerun = self.runner(run_dir, None)
        local = _summarise(rerun["ticks"], manifest)
        steps.append(Step("rerun_on_esmini", _rerun_text(local, rerun),
                          {"plant": rerun.get("plant", PLANT), "geometry_source": rerun.get("geometry_source"),
                           "ticks": len(rerun["ticks"])}))

        comparison = _compare(carla, local, inputs["ticks"], rerun["ticks"], manifest)
        steps.append(Step("compare", _compare_text(comparison), comparison))

        verdict = _verdict(comparison)
        baseline = None
        if verdict != "reproduced":
            baseline = _summarise(self.runner(run_dir, "none")["ticks"], manifest)
            text = ("fault 없이도 esmini에서 MPC→LQR 인계가 난다. 로컬 차량 모델 단독으로 궤도를 벗어난다."
                    if baseline["switch_t"] is not None else
                    f"fault 없이는 인계가 없다 (최대 횡오차 {baseline['max_abs_lane_offset']:.2f} m). 실패는 fault가 만든다.")
            steps.append(Step("rerun_without_fault", text, {"switch_t": baseline["switch_t"],
                                                            "max_abs_lane_offset": baseline["max_abs_lane_offset"]}))

        friction = manifest.get("tire_friction_scale")
        tyre = None
        if verdict == "reproduced_shifted" and friction not in (None, 1.0):
            scaled = _summarise(self.runner(run_dir, None, float(friction))["ticks"], manifest)
            tyre = _compare(comparison["carla"], scaled, inputs["ticks"], [], manifest)
            before, after = comparison["switch_shift_s"], tyre["switch_shift_s"]
            if after is None:
                text = f"타이어 강성 ×{friction}로는 인계가 나지 않았다."
            else:
                text = f"타이어 강성 ×{friction}로 다시 돌리니 Δ {before:+.2f}s → {after:+.2f}s. " + (
                    "마찰 차이가 시점 차이의 큰 몫이다." if abs(after) < abs(before) * 0.6 else "마찰만으로는 설명되지 않는다.")
            steps.append(Step("rerun_with_tyre_scale", text, {"tyre_scale": friction, "switch_shift_s": after}))
            comparison["tyre_scaled_switch_shift_s"] = after

        gaps = _explain(comparison, manifest, rerun, baseline)
        steps.append(Step("explain_gap", f"차이 원인 후보 {len(gaps)}개", {"gaps": gaps}))
        return CarlaReproduction(verdict=verdict, summary=_summary(verdict, comparison), steps=steps,
                                 comparison=comparison, gaps=gaps)

    def _rerun_isolated(self, run_dir: Path, fault: str | None, tyre_scale: float = 1.0) -> dict:
        with tempfile.TemporaryDirectory(prefix="carla_rerun_") as tmp:
            out = Path(tmp) / "rerun.json"
            cmd = [sys.executable, "-m", "carla_capture.esmini_closed_loop", str(run_dir), "--esmini", self.home, "--json", str(out)]
            if fault:
                cmd += ["--fault", fault]
            if tyre_scale != 1.0:
                cmd += ["--tyre-scale", str(tyre_scale)]
            subprocess.run(cmd, check=True, cwd=str(REPO), timeout=600, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            return json.loads(out.read_text(encoding="utf-8"))


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _inspect_text(run_dir: Path, inputs: dict, manifest: dict) -> str:
    head = f"{manifest.get('run_id', run_dir.name)} · {manifest.get('town', '?')} · fault {manifest.get('fault_mode', '?')} @ {manifest.get('fault_start_s', '?')}s"
    if inputs["missing"]:
        return head + " · 없음: " + ", ".join(inputs["missing"])
    return head + f" · 도로·경로·시작 자세·CARLA 틱 {len(inputs['ticks'])}개 확인"


def _request(name: str, manifest: dict, failure_time_s: float | None) -> dict:
    reasons = {
        "map.xodr": "esmini가 같은 도로를 쓰려면 CARLA 맵의 OpenDRIVE가 필요",
        "poses.json": "자차 시작 자세와 주변 차량 궤적이 필요",
        "map.json": "플래너 경로가 필요",
        "map.json ego_route": "플래너 경로(월드 좌표)가 필요",
        "manifest.json": "fault 설정이 필요",
    }
    end = failure_time_s if failure_time_s is not None else float(manifest.get("fault_start_s", 0.0)) + 5.0
    return {"topic": f"run.{name.split()[0]}", "t_start": 0.0, "t_end": round(end, 2),
            "reason": reasons.get(name, "재현 입력"), "requester": "reproduction_agent"}


def _summarise(ticks: list[dict], manifest: dict) -> dict:
    switch = next((row for row in ticks if row.get("active_controller") not in (None, "mpc")), None)
    offsets = [abs(row.get("lane_offset_m") or 0.0) for row in ticks]
    return {
        "switch_t": switch["t"] if switch else None,
        "switch_reason": switch.get("supervisor_reason") if switch else None,
        "lane_offset_at_switch": switch.get("lane_offset_m") if switch else None,
        "max_abs_lane_offset": max(offsets) if offsets else 0.0,
        "end_t": ticks[-1]["t"] if ticks else 0.0,
    }


def _series(ticks: list[dict], key: str, t0: float, t1: float) -> tuple[np.ndarray, np.ndarray]:
    rows = [(row["t"], row.get(key)) for row in ticks if t0 <= row["t"] <= t1 and row.get(key) is not None]
    if not rows:
        return np.array([]), np.array([])
    t, v = zip(*rows)
    return np.asarray(t, float), np.asarray(v, float)


def _rms_gap(a: list[dict], b: list[dict], key: str, t0: float, t1: float) -> float | None:
    ta, va = _series(a, key, t0, t1)
    tb, vb = _series(b, key, t0, t1)
    if len(ta) < 3 or len(tb) < 3:
        return None
    grid = np.arange(max(ta[0], tb[0]), min(ta[-1], tb[-1]), 0.05)
    if len(grid) < 3:
        return None
    return float(np.sqrt(np.mean((np.interp(grid, ta, va) - np.interp(grid, tb, vb)) ** 2)))


def _compare(carla: dict, local: dict, carla_ticks, local_ticks, manifest: dict) -> dict:
    fault_at = float(manifest.get("fault_start_s", 0.0))
    shift = None if carla["switch_t"] is None or local["switch_t"] is None else round(local["switch_t"] - carla["switch_t"], 3)
    pre_start = max(5.0, fault_at - 10.0)
    return {
        "carla": carla,
        "esmini": local,
        "switch_shift_s": shift,
        "same_reason": carla["switch_reason"] == local["switch_reason"] and carla["switch_reason"] is not None,
        "pre_fault_window": [pre_start, fault_at],
        "pre_fault_tracking_rms_gap_m": _rms_gap(carla_ticks, local_ticks, "tracking_error_m", pre_start, fault_at),
        "fault_window_lane_offset_rms_gap_m": _rms_gap(carla_ticks, local_ticks, "lane_offset_m", fault_at,
                                                       min(carla["switch_t"] or fault_at + 3, local["switch_t"] or fault_at + 3)),
        "tolerance_s": TOLERANCE_S,
    }


def _verdict(c: dict) -> str:
    if c["esmini"]["switch_t"] is None:
        return "not_reproduced"
    if c["same_reason"] and c["switch_shift_s"] is not None and abs(c["switch_shift_s"]) <= TOLERANCE_S:
        return "reproduced"
    return "reproduced_shifted"


def _explain(c: dict, manifest: dict, rerun: dict, baseline: dict | None) -> list[str]:
    gaps = [f"차량 모델: CARLA는 PhysX, esmini 재실행은 {rerun.get('plant', PLANT)}."]
    friction = manifest.get("tire_friction_scale")
    if friction not in (None, 1.0):
        gaps.append(f"타이어 마찰 {friction}배: CARLA에는 적용됐고 esmini 선형 타이어 모델에는 없다. 같은 조향에 덜 미끄러져 횡오차가 늦게 쌓일 수 있다.")
    if rerun.get("geometry_source") != "poses.json ego_geometry":
        gaps.append("차량 질량·축거·조향 한계를 런에서 읽지 못해 스택 기본값을 썼다.")
    pre = c.get("pre_fault_tracking_rms_gap_m")
    if pre is not None:
        gaps.append(f"fault 전 추종 오차 차이 RMS {pre:.3f} m: " + ("두 플랜트가 정상 주행에서는 거의 같게 움직인다." if pre < 0.05 else "정상 주행부터 다르게 움직인다. 플랜트 차이가 크다."))
    shift = c.get("switch_shift_s")
    if shift is not None and abs(shift) > TOLERANCE_S:
        gaps.append(f"인계 시점이 {shift:+.2f}s 움직였다. drift는 시간에 비례해 커지므로 횡오차가 0.6 m 문턱에 닿는 시점이 플랜트 응답에 민감하다.")
    gaps.append("CARLA 쪽 throttle/brake PI와 조향 곡선 대신 가속도 명령과 직접 조향각을 쓴다. 액추에이터 지연이 없다.")
    if baseline is not None and baseline["switch_t"] is not None:
        gaps.append("fault 없이도 esmini에서 인계가 나서, 이 재실행의 인계를 fault 효과로만 볼 수 없다.")
    return gaps


def _rerun_text(local: dict, rerun: dict) -> str:
    switch = f"MPC→LQR t={local['switch_t']:.2f}s ({local['switch_reason']})" if local["switch_t"] is not None else "인계 없음"
    return f"같은 도로·경로·시작 자세·fault로 닫힌 루프 재실행 → {switch}"


def _compare_text(c: dict) -> str:
    carla, local = c["carla"], c["esmini"]
    if carla["switch_t"] is None:
        return "CARLA 기록에 인계가 없다"
    if local["switch_t"] is None:
        return f"CARLA는 {carla['switch_t']:.2f}s에 인계, esmini는 인계 없음"
    return (f"CARLA {carla['switch_t']:.2f}s vs esmini {local['switch_t']:.2f}s (Δ {c['switch_shift_s']:+.2f}s), "
            f"사유 {'같음' if c['same_reason'] else '다름'}")


def _summary(verdict: str, c: dict) -> str:
    carla, local = c["carla"], c["esmini"]
    if verdict == "not_reproduced":
        return f"esmini 재실행에서는 인계가 나지 않았다. CARLA 인계 {carla['switch_t']}s. 차이 원인 후보를 확인해야 한다."
    head = f"인계 CARLA {carla['switch_t']:.2f}s vs 로컬 esmini {local['switch_t']:.2f}s (Δ {c['switch_shift_s']:+.2f}s, 허용 ±{TOLERANCE_S}s)"
    if verdict == "reproduced":
        return head + ". 같은 사유로 재현됐다."
    return head + (". 같은 사유로 났지만 시점이 밀렸다." if c["same_reason"] else ". 사유가 다르다.")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--esmini", required=True)
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    report = CarlaReproductionAgent(args.esmini).run(args.run_dir)
    if args.json:
        args.json.write_text(json.dumps(report.to_dict(), ensure_ascii=False), encoding="utf-8")
    for step in report.steps:
        print(f"[{step.tool}] {step.summary}")
    print(f"=> {report.verdict}: {report.summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
