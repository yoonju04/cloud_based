from pathlib import Path

from handoff.convert import load_capsule_dir
from handoff.evidence import FUNCTIONS
from handoff.harness import AgentLimitError, Limits, run_agents
from handoff.llm import MockProvider, bedrock_converse_kwargs, openai_body
from handoff.evidence import TOOL_SCHEMAS

ROOT = Path(__file__).resolve().parents[1]
CUT_IN = ROOT / "fixtures" / "capsules" / "cut_in_gap_m_14_seed1"


def test_mock_agent_cites_tool_evidence_and_matches_the_control_label():
    capsule = load_capsule_dir(CUT_IN)
    run = run_agents(capsule, MockProvider())
    assert run.diagnosis.primary_layer == "control"
    assert run.audit.tool_calls() == 11  # 5 evidence tools, 1 denied read, 5 experiments
    assert run.audit.denials() == 1
    denied = next(row for row in run.audit.rows if row["decision"] == "deny")
    assert denied["arguments"]["capsule_key"] == "cap_other"
    cited = [item for hypothesis in run.diagnosis.hypotheses for item in hypothesis.evidence_ids]
    produced = {row["result"]["evidence_id"] for row in run.audit.rows if row["decision"] == "allow"}
    assert cited
    assert set(cited) <= produced


def test_agent_scores_the_tool_payload_it_was_given(monkeypatch):
    capsule = load_capsule_dir(CUT_IN)
    real = FUNCTIONS["braking_metrics"]

    def patched(capsule, arguments):
        payload = real(capsule, arguments)
        payload["first_detection_s"] = {
            "local": {"Stopped": 0.0, "Other": 0.0},
            "sil": {"Stopped": 3.0, "Other": 0.0},
        }
        return payload

    monkeypatch.setitem(FUNCTIONS, "braking_metrics", patched)
    run = run_agents(capsule, MockProvider())
    assert run.diagnosis.primary_layer == "perception"
    assert "Stopped" in run.diagnosis.hypotheses[0].claim


def test_turn_limit_stops_the_loop():
    capsule = load_capsule_dir(CUT_IN)
    try:
        run_agents(capsule, MockProvider(), limits=Limits(max_turns=2, max_tool_calls=12, timeout_s=5))
    except AgentLimitError as exc:
        assert "turn" in str(exc)
    else:
        raise AssertionError("expected the turn limit")


def test_provider_payloads_match_bedrock_and_openai_shapes():
    messages = [
        {"role": "system", "content": "role: sender"},
        {"role": "user", "content": "capsule_key: cap_a"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "call-1", "name": "read_results", "arguments": {"capsule_key": "cap_a"}}]},
        {"role": "tool", "tool_call_id": "call-1", "name": "read_results", "content": "{}"},
    ]
    bedrock = bedrock_converse_kwargs(messages, TOOL_SCHEMAS, "anthropic.test")
    assert bedrock["modelId"] == "anthropic.test"
    spec = bedrock["toolConfig"]["tools"][0]["toolSpec"]
    assert spec["inputSchema"]["json"]["type"] == "object"
    assert bedrock["system"][0]["text"].startswith("role: sender")
    tool_use = bedrock["messages"][1]["content"][0]["toolUse"]
    assert tool_use["name"] == "read_results"

    body = openai_body(messages, TOOL_SCHEMAS, "gpt-test")
    assert body["model"] == "gpt-test"
    assert body["tools"][0]["type"] == "function"
    assert body["tools"][0]["function"]["parameters"]["required"] == ["capsule_key"]
    assert body["messages"][2]["tool_calls"][0]["function"]["name"] == "read_results"
    assert body["messages"][3]["role"] == "tool"
