"""Reproduce the SIL failure here and take its conditions away one at a time.

This is the developer's side. It uses `sil-failure-platform/fidelity`: the conditions are
measured from the SIL trace, put into esmini (or the Python world, for a capsule that was
recorded there), and removed one by one. `judge` and `conclude` turn the numbers into a diagnosis.
No model output goes into either.
"""

from __future__ import annotations

import os
import random
import sys
from dataclasses import asdict
from pathlib import Path

from handoff.models import Capsule, Diagnosis, Hypothesis, PairedResult

PLATFORM = Path(os.environ.get("HANDOFF_PLATFORM_DIR") or Path(__file__).resolve().parents[2] / "sil-failure-platform")
if str(PLATFORM) not in sys.path:
    sys.path.append(str(PLATFORM))

from fidelity.realism import LOCAL  # noqa: E402
from fidelity.reproduce import Lab, avoids, brief  # noqa: E402
from fidelity.run import Result  # noqa: E402
from fidelity.scenarios import DT_S, build  # noqa: E402
from fidelity.stack import Detection, Stack  # noqa: E402

# experiment -> (layer it speaks about, what is true if the numbers support it)
EXPERIMENTS: dict[str, tuple[str | None, str]] = {
    "reproduce": (None, "SIL 기록에서 잰 조건을 넣으면 개발자 시뮬레이터에서도 같은 충돌이 난다"),
    "remove_sight": ("perception", "차가 가려지지 않았으면 충돌하지 않았다"),
    "remove_sensor": ("perception", "라이다 주기와 노이즈가 없었으면 충돌하지 않았다"),
    "replay_software": ("planning", "같은 입력인데 개발자 쪽 소프트웨어가 SIL과 다르게 판단한다"),
    "remove_brake": ("control", "브레이크가 바로 반응했으면 충돌하지 않았다"),
    "sil_simulator_local": ("environment", "SIL 조건을 빼도 테스트팀 시뮬레이터에서는 충돌한다"),
}
# The last one needs the test team's simulator, so a person has to approve it.
HERE = tuple(e for e in EXPERIMENTS if e != "sil_simulator_local")
# With several needed conditions the one that comes first in the car's own order is primary.
ORDER = ("environment", "perception", "planning", "control")
MAX_SIMULATIONS = 80
REQUEST_TOLERANCE_MPS2 = 0.05
START_TOLERANCE_M = 0.5  # the closest two scenes of one sweep start 1.6 m apart


def simulator_kind(name: str) -> str:
    return name.split(" ")[0].lower()


def only_sil_fails(result: PairedResult) -> bool:
    return result.local.verdict == "PASS" and result.sil.verdict == "FAIL"


class SimulatorMissing(RuntimeError):
    pass


def default_backend() -> str:
    """esmini, the developer's simulator. The Python world is used only when
    HANDOFF_SIM_BACKEND=python says so (tests, the Docker demo): falling back to it
    quietly would change the experiments without anyone seeing it."""
    chosen = os.environ.get("HANDOFF_SIM_BACKEND")
    if chosen:
        return chosen
    if Path(os.environ.get("ESMINI_LIB_PATH") or "missing").is_file():
        return "esmini"
    raise SimulatorMissing("esmini not found: set ESMINI_LIB_PATH to esminiLib.dll (or libesminiLib.so), "
                           "or HANDOFF_SIM_BACKEND=python to use the Python world on purpose")


def backend_for(capsule: Capsule) -> str:
    """Where this capsule's experiments run. A capsule recorded in the Python world is
    reproduced there: in esmini the same conditions are a different world and the crash
    does not come back. A CARLA or esmini record is reproduced in esmini."""
    if capsule.manifest.backend == "python":
        return "python"
    return default_backend()


def sil_record(capsule: Capsule) -> dict:
    """The SIL run as a fidelity record, without the test team's settings. Only the noise size is kept, the trace does not show it."""
    side = capsule.result.sil
    return {
        "scenario": capsule.manifest.scenario.key, "seed": capsule.manifest.seed, "simulator": side.simulator, "verdict": side.verdict,
        "contact_s": side.contact_s, "contact_speed_mps": side.contact_speed_mps, "brake_request_s": side.brake_request_s,
        "realism": {"position_noise_m": capsule.manifest.realism["sil"].position_noise_m},
        "ticks": [tick.model_dump() for tick in capsule.sil_ticks],
    }


class SimulationLimit(RuntimeError):
    pass


class CountedLab(Lab):
    """Stops before the run that would go over the limit. Runs that are already known are free."""

    def __init__(self, record: dict, backend: str, limit: int) -> None:
        super().__init__(record, backend)
        self.limit = limit

    def run(self, use, seed=None, *, viewer=False) -> Result:
        known = (tuple(use), self.record["seed"] if seed is None else seed) in self._runs
        if not known and len(self._runs) >= self.limit:
            raise SimulationLimit(f"simulation limit {self.limit}")
        return super().run(use, seed, viewer=viewer)


class Experiments:
    """The experiments of one capsule. Each runs once, whoever asks for it first."""

    def __init__(self, capsule: Capsule, *, backend: str | None = None, limit: int = MAX_SIMULATIONS) -> None:
        self.capsule, self.backend, self.limit = capsule, backend or backend_for(capsule), limit
        self.record = sil_record(capsule)
        self.needed = only_sil_fails(capsule.result)
        self.found: dict[str, dict] = {}
        self._lab: CountedLab | None = None

    @property
    def simulations(self) -> int:
        return len(self._lab._runs) if self._lab else 0

    def run(self, name: str) -> dict:
        """Numbers only. What they mean is for `judge`, so an agent has to read them itself."""
        if not self.needed:
            return {"not_run": "only for a capsule where local passes and SIL collides"}
        if name not in self.found:
            try:
                self.found[name] = self._measure(name)
            except Exception as exc:  # over the limit, too little braking to measure, no simulator: the case goes on without it
                self.found[name] = {"not_run": f"{type(exc).__name__}: {exc}"}
        return dict(self.found[name])

    def _measure(self, name: str) -> dict:
        if name == "replay_software":
            return replay_software(self.record)
        if self._lab is None:
            self._lab = CountedLab(self.record, self.backend, self.limit)
        if name == "reproduce":
            again = {k: v for k, v in self._lab.reproduce().items() if k != "reproduced"}
            return {"measured_from_sil": asdict(self._lab.measured), "ideal_conditions": self._lab.local(), "sil_conditions": again}
        removed = name.removeprefix("remove_")
        return {"removed": removed, **{k: v for k, v in self._lab.without(removed).items() if k != "conditions"}}

    def finish(self) -> dict[str, dict]:
        """Everything that can be found out here, with a status for each experiment."""
        if not self.needed:
            return {}
        found = {name: self.run(name) for name in HERE}
        rows = {name: {"status": judge(name, evidence, found["reproduce"]), "evidence": evidence} for name, evidence in found.items()}
        rows["sil_simulator_local"] = self._sil_simulator_local()
        return rows

    def _sil_simulator_local(self) -> dict:
        local, sil = self.capsule.result.local, self.capsule.result.sil
        if simulator_kind(local.simulator) == simulator_kind(sil.simulator):  # the capsule already holds that run
            return {"status": "rejected", "evidence": {"simulator": local.simulator, "verdict": local.verdict, "min_gap_m": local.min_gap_m, "contact_s": local.contact_s}}
        return {"status": "waiting_for_approval", "evidence": None}


def replay_software(record: dict) -> dict:
    """Feed the recorded inputs to this machine's software, without a simulator, and compare its decisions."""
    rng, stack, noise = random.Random(record["seed"]), Stack(DT_S), record["realism"]["position_noise_m"]
    braked, largest = None, 0.0
    for tick in record["ticks"]:
        detections = None
        if tick["sensor_frame"]:
            detections = []
            for name in sorted(tick["visible"]):  # the order `fidelity.run` draws its noise in
                gap, lateral = (tick["cars"][name][k] + (rng.gauss(0.0, noise) if noise else 0.0) for k in ("gap", "lateral"))
                detections.append(Detection(tick["t"], gap, lateral))
        request = stack.step(tick["t"], tick["ego_speed"], detections)
        largest = max(largest, abs(request - tick["request"]))
        if stack.braking and braked is None:
            braked = tick["t"]
    return {"ticks": len(record["ticks"]), "brake_request_s": braked, "recorded_brake_request_s": record["brake_request_s"],
            "largest_request_difference_mps2": round(largest, 3)}


def reproduced(evidence: dict) -> bool:
    from fidelity.reproduce import TOLERANCE_S

    again = evidence.get("sil_conditions")
    return bool(again) and again["contact_shift_s"] is not None and abs(again["contact_shift_s"]) <= TOLERANCE_S and again["car_hit"] == again["recorded"]["car_hit"]


def judge(name: str, evidence: dict, reproduction: dict) -> str:
    """supported, rejected or inconclusive, from the numbers alone."""
    if "not_run" in evidence:
        return "inconclusive"
    if name == "reproduce":
        return "supported" if reproduced(evidence) else "rejected"
    if name == "replay_software":
        same = evidence["brake_request_s"] == evidence["recorded_brake_request_s"] and evidence["largest_request_difference_mps2"] <= REQUEST_TOLERANCE_MPS2
        return "rejected" if same else "supported"
    if not reproduced(reproduction):
        return "inconclusive"  # taking a condition out of a run that is not the failure says nothing
    if avoids(evidence):
        return "supported"
    return "rejected" if evidence["collided"] else "inconclusive"


def conclude(result: PairedResult, rows: dict[str, dict]) -> Diagnosis:
    if result.local.verdict == "FAIL" and result.sil.verdict == "FAIL":
        return Diagnosis(primary_layer="shared", summary="로컬과 SIL이 모두 충돌한다. SIL에서만 나는 실패가 아니다.")
    if not only_sil_fails(result):
        luck = " SIL은 이유 없이 먼저 제동해서 안 부딪힌 것이라 안전한 통과가 아니다." if result.sil.phantom_brake else ""
        return Diagnosis(primary_layer="none", summary="SIL에서만 나는 충돌이 없다." + luck)
    hypotheses = [Hypothesis(layer=EXPERIMENTS[name][0], claim=EXPERIMENTS[name][1], evidence_ids=[f"exp:{name}"], confidence=1.0)  # type: ignore[arg-type]
                  for name, row in rows.items() if EXPERIMENTS[name][0] and row["status"] == "supported"]
    hypotheses.sort(key=lambda h: ORDER.index(h.layer))
    if not hypotheses:
        why = "조건을 하나씩 빼도 충돌이 사라지지 않았다." if rows["reproduce"]["status"] == "supported" else "개발자 시뮬레이터에서 같은 충돌을 만들지 못했다."
        return Diagnosis(primary_layer="none", summary=f"SIL에서만 충돌하지만 실험으로 원인 영역을 찾지 못했다. {why}")
    return Diagnosis(primary_layer=hypotheses[0].layer, summary="SIL에서만 충돌한다. 실험으로 확인된 것: " + " / ".join(h.claim for h in hypotheses), hypotheses=hypotheses)


def sil_simulator_command(capsule: Capsule) -> str:
    key, backend = capsule.manifest.scenario.key, capsule.manifest.backend
    if _starts_like(capsule, {o.name: o.ahead_m for o in build(key).others}):
        return f"python -m fidelity.cli run {key} local --backend {backend}"
    return f"python -m fidelity.cli sweep {key} --backend {backend} --seeds 1"  # not the standard scene, its local run is in the sweep


def check_sil_simulator_run(capsule: Capsule, run: dict) -> dict:
    """The test team's run with ideal conditions, after checking that it is that run."""
    try:
        wrong = [why for bad, why in (
            (run["scenario"] != capsule.manifest.scenario.key, "다른 시나리오다"),
            (simulator_kind(run["simulator"]) != simulator_kind(capsule.result.sil.simulator), f"테스트팀 시뮬레이터가 아니다 ({run['simulator']})"),
            (run["realism"] != asdict(LOCAL), "로컬 조건이 아니다"),
            (not _starts_like(capsule, {n: c["gap"] for n, c in run["ticks"][0]["cars"].items()}), "차들의 시작 거리가 다르다"),
        ) if bad]
        evidence = brief(Result(**run))
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError(f"실행 기록이 아니다 ({type(exc).__name__})") from exc
    if wrong:
        raise ValueError(", ".join(wrong))
    status = "supported" if run["verdict"] == "FAIL" else "inconclusive" if run["phantom_brake"] else "rejected"
    return {"status": status, "evidence": evidence}


def _starts_like(capsule: Capsule, gaps: dict[str, float]) -> bool:
    mine = {n: c.gap for n, c in capsule.sil_ticks[0].cars.items()}
    return mine.keys() == gaps.keys() and all(abs(mine[n] - gaps[n]) <= START_TOLERANCE_M for n in mine)


def own_local_run(record: dict, backend: str | None = None) -> tuple[dict, float]:
    """The developer's ideal run of a recorded SIL scene, and the scene's parameter. For a SIL record that came alone."""
    from fidelity.reproduce import scene_of
    from fidelity.run import run

    scene, start = scene_of(record), {n: c["gap"] for n, c in record["ticks"][0]["cars"].items()}
    close = [v for v in scene.sweep_values if all(abs(o.ahead_m - start[o.name]) <= START_TOLERANCE_M for o in build(scene.key, v).others)]
    if len(close) != 1:
        raise ValueError("the starting distances match no known scene")
    return run(scene, LOCAL, backend or default_backend(), seed=record["seed"]).to_dict(), close[0]
