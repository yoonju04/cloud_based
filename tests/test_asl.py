import json

from p2_verification.states import ASL_PATH, USED_STATES


def _targets(state: dict):
    for key in ("Next", "Default"):
        if key in state:
            yield state[key]
    for choice in state.get("Choices", []):
        yield choice["Next"]
    for catch in state.get("Catch", []):
        yield catch["Next"]


def test_state_machine_covers_both_approval_waits():
    document = json.loads(ASL_PATH.read_text())
    states = document["States"]
    assert document["StartAt"] in states
    for name in USED_STATES:
        assert name in states
    for name in ("WaitForDataApproval", "WaitForGpuApproval"):
        assert states[name]["Resource"].endswith("waitForTaskToken")
        assert "taskToken.$" in json.dumps(states[name]["Parameters"])
    decisions = {choice["StringEquals"] for choice in states["PolicyChoice"]["Choices"]}
    assert decisions == {"allow_presigned", "needs_approval", "deny"}
    for name, state in states.items():
        terminal = state.get("Type") in {"Succeed", "Fail"} or state.get("End") is True
        if terminal:
            assert "Next" not in state
            continue
        for target in _targets(state):
            assert target in states, f"{name} -> {target}"
        assert list(_targets(state)), name
