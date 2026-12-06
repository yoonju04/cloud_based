"""Experiment runners.

`LocalKinematicRunner` is the demo stand-in (P2 stub with a real pure
function behind it). `AwsBatchRunner` is the unimplemented GPU path.
"""

from __future__ import annotations

from sim_stack.aeb import generate_log, planning_reference


class LocalKinematicRunner:
    implementation = "local-stub"
    phase = "P2"

    def run(self, changeset: dict) -> dict:
        if changeset.get("fault") == "crash":
            return {
                "execution_status": "failed",
                "verdict": None,
                "implementation": self.implementation,
                "note": "잡이 죽어서 실행 상태가 failed다. 요구사항 판정은 비어 있다.",
            }
        if changeset.get("module") == "planning" and changeset.get("image") == "reference":
            log = generate_log(planning_fn=planning_reference)
            passed = log.failure_time_s is None
            return {
                "execution_status": "succeeded",
                "verdict": "pass" if passed else "fail",
                "collision_time_s": log.failure_time_s,
                "implementation": self.implementation,
                "note": "AWS Batch GPU 작업이 아니다. 로컬 기구학에서 판단 함수만 참조 버전으로 바꿨다.",
            }
        return {
            "execution_status": "succeeded",
            "verdict": "invalid",
            "implementation": self.implementation,
            "note": "이 변경은 로컬 스탠드인에서 비교 대상으로 해석할 수 없다.",
        }


class EsminiRunner(LocalKinematicRunner):
    """Same comparison, run closed loop on esmini on this machine."""

    phase = "P2"

    def __init__(self, home: str):
        from sim_stack.esmini_aeb import esmini_version, esmini_home

        self.home = esmini_home(home)
        self.implementation = f"esmini {esmini_version(self.home)}"

    def run(self, changeset: dict) -> dict:
        if changeset.get("module") != "planning" or changeset.get("image") != "reference":
            return super().run(changeset)
        from sim_stack.esmini_aeb import run_isolated

        log = run_isolated(planning="reference", home=self.home)
        passed = log.failure_time_s is None
        return {
            "execution_status": "succeeded",
            "verdict": "pass" if passed else "fail",
            "collision_time_s": log.failure_time_s,
            "implementation": self.implementation,
            "note": (
                "같은 esmini 시나리오에서 판단 함수만 참조 버전으로 바꿨다. "
                + ("충돌 없이 끝났다." if passed else f"여전히 {log.failure_time_s:.1f}초에 충돌했다.")
            ),
        }


class AwsBatchRunner:
    """TODO(P2): CARLA + target stack + sidecar logger on Batch GPU."""

    implementation = "unimplemented"
    phase = "P2"

    def run(self, changeset: dict) -> dict:  # noqa: ARG002
        raise NotImplementedError(
            "P2 TODO: AWS Batch multi-container GPU "
            "(CARLA, swappable autonomy stack, sidecar MCAP logger)."
        )
