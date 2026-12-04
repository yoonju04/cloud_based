import pytest

from p2_verification.runner import AwsBatchRunner, LocalKinematicRunner


def test_reference_planning_passes_and_a_crash_has_no_verdict():
    runner = LocalKinematicRunner()
    passed = runner.run({"module": "planning", "image": "reference"})
    assert passed["execution_status"] == "succeeded"
    assert passed["verdict"] == "pass"
    assert passed["collision_time_s"] is None

    crashed = runner.run({"fault": "crash"})
    assert crashed["execution_status"] == "failed"
    assert crashed["verdict"] is None

    unknown = runner.run({"module": "map", "image": "other"})
    assert unknown["execution_status"] == "succeeded"
    assert unknown["verdict"] == "invalid"


def test_batch_runner_is_not_implemented():
    with pytest.raises(NotImplementedError):
        AwsBatchRunner().run({"module": "planning"})
