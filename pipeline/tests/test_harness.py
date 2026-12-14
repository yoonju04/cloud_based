import json
import os
import urllib.error
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from handoff.api import create_app
from handoff.cli import main
from handoff.convert import capsule_from_sil_run, load_capsule_dir
from handoff.harness import AgentLimitError, Limits, is_known, run_agents
from handoff.llm import BedrockProvider, LLMResult, MockProvider, bedrock_converse_kwargs
from handoff.policy import PolicyBroker
from handoff.reproduction import Experiments, SimulatorMissing, conclude, default_backend, judge
from handoff.resources import Settings, build_services
from handoff.rules import diagnose_capsule
from handoff.workflow import process_one, submit

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CUT_IN = FIXTURES / "capsules" / "cut_in_gap_m_10_seed0"
BOTH_COLLIDE = FIXTURES / "capsules" / "cut_in_gap_m_8_seed0"
CARLA_HIDDEN = FIXTURES / "carla" / "hidden_stopped_car_reveal_ttc_s_1_seed0"


@pytest.fixture(autouse=True)
def python_world(monkeypatch):
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")


class Edited(MockProvider):
    """The mock, with its hypothesis changed the first `times` times."""

    def __init__(self, edit, times=1):
        super().__init__()
        self.edit, self.times, self.heard = edit, times, []

    def complete(self, messages, tools, *, timeout_s):
        self.heard.append(messages[-1].get("content") or "")
        result = super().complete(messages, tools, timeout_s=timeout_s)
        if result.content and '"hypothesis"' in result.content and self.times:
            self.times -= 1
            envelope = json.loads(result.content)
            return LLMResult(content=self.edit(envelope) or json.dumps(envelope))
        return result


def _cite(envelope):
    envelope["payload"]["hypotheses"][0]["evidence_ids"].append("ev-made-up-1")


def _number(envelope):
    envelope["payload"]["summary"] = "충돌 속도는 87.31 m/s이다."


def _layer(envelope):
    envelope["payload"]["hypotheses"][0]["layer"] = envelope["payload"]["primary_layer"] = "environment"


def _shared(envelope):
    envelope["payload"].update(primary_layer="shared", hypotheses=[])


@pytest.mark.parametrize("edit, why", [
    (lambda envelope: "not json", ""),
    (_cite, "ev-made-up-1"),
    (_number, "87.31"),
    (_layer, "environment"),
    (_shared, "shared"),
])
def test_a_bad_answer_is_sent_back_with_the_reason_and_the_next_one_counts(edit, why):
    provider = Edited(edit)
    run = run_agents(load_capsule_dir(CUT_IN), provider)
    assert run.diagnosis.primary_layer == "control"
    assert run.usage["rejections"] == 1
    assert any(text.startswith("Rejected:") and why in text for text in provider.heard)
    assert [row["decision"] for row in run.audit.rows].count("reject") == 1


class Investigating(MockProvider):
    """The mock, with the first handoff of the sender changed. Keeps what the receiver is given."""

    def __init__(self, edit, times=1):
        super().__init__()
        self.edit, self.times, self.given, self.heard = edit, times, None, []

    def complete(self, messages, tools, *, timeout_s):
        self.heard.append(messages[-1].get("content") or "")
        if "role: receiver" in messages[0]["content"]:
            self.given = json.loads(messages[2]["content"])["payload"]
        result = super().complete(messages, tools, timeout_s=timeout_s)
        if result.content and '"kind": "handoff"' in result.content and self.times:
            self.times -= 1
            envelope = json.loads(result.content)
            self.edit(envelope["payload"])
            return LLMResult(content=json.dumps(envelope))
        return result


def _leave_out(tool):
    def edit(payload):
        payload["evidence_ids"] = [e for e in payload["evidence_ids"] if tool not in e]
        for suspicion in payload["suspicions"]:
            suspicion["evidence_ids"] = [e for e in payload["evidence_ids"] if "read_results" in e]
        payload["summary"] = "로컬은 통과하고 SIL은 충돌했다."
        for suspicion in payload["suspicions"]:
            suspicion["claim"] = "브레이크가 늦었을 수 있다."
    return edit


@pytest.mark.parametrize("edit, why", [
    (_leave_out("read_results"), "read_results"),
    (lambda p: p.update(suspicions=[]), "at least one"),
    (lambda p: p.update(suspicions=p["suspicions"] * 2), "at most once"),
    (lambda p: p["suspicions"][0].update(experiment="reproduce"), "experiment"),
    (lambda p: p["suspicions"][0].update(claim="87.31초 늦었다."), "87.31"),
])
def test_a_bad_handoff_goes_back_to_the_investigation_agent(edit, why):
    provider = Investigating(edit)
    run = run_agents(load_capsule_dir(CUT_IN), provider)
    assert run.usage["rejections"] == 1
    assert any(text.startswith("Rejected:") and why in text for text in provider.heard)


def test_the_developers_side_gets_only_the_evidence_that_was_handed_over():
    provider = Investigating(_leave_out("align_timeseries"))
    run = run_agents(load_capsule_dir(CUT_IN), provider)
    assert run.usage["rejections"] == 0
    assert {e["tool"] for e in provider.given["evidence"]} == {"diff_manifest", "read_results", "braking_metrics", "slice_pre_contact"}
    assert provider.given["status"] == "unverified"


def test_a_wrong_suspicion_changes_neither_the_experiments_nor_the_conclusion():
    capsule = load_capsule_dir(CUT_IN)
    experiments = Experiments(capsule)
    run = run_agents(capsule, Investigating(lambda p: p["suspicions"][0].update(experiment="remove_sight")), experiments=experiments)
    assert run.investigation["suspicions"][0]["experiment"] == "remove_sight"
    assert {"reproduce", "remove_sight", "remove_sensor", "replay_software", "remove_brake"} == set(experiments.found)
    found = experiments.finish()
    assert found["remove_sight"]["status"] == "rejected"
    assert conclude(capsule.result, found).primary_layer == "control"


def test_an_agent_that_never_corrects_itself_is_stopped():
    with pytest.raises(AgentLimitError, match="87.31") as stopped:
        run_agents(load_capsule_dir(CUT_IN), Edited(_number, times=99), limits=Limits(max_rejections=2))
    assert stopped.value.usage["rejections"] == 3


def test_the_receiver_gets_experiments_only_for_a_sil_only_failure_and_never_the_recordings():
    offered = []

    class Watching(MockProvider):
        def complete(self, messages, tools, *, timeout_s):
            offered.append((messages[0]["content"].split()[1], {tool["name"] for tool in tools}))
            return super().complete(messages, tools, timeout_s=timeout_s)

    run_agents(load_capsule_dir(CUT_IN), Watching())
    receiver = [tools for actor, tools in offered if actor == "receiver"]
    assert offered[0][0] == "sender" and all(tools == {"run_experiment"} for tools in receiver)
    assert all("run_experiment" not in tools for actor, tools in offered if actor == "sender")
    offered.clear()
    run_agents(load_capsule_dir(BOTH_COLLIDE), Watching())
    assert all(tools == set() for actor, tools in offered if actor == "receiver")


def test_the_broker_keeps_the_two_tool_sets_apart():
    broker, mine = PolicyBroker(), {"capsule_key": "cap_a"}
    assert not broker.authorize("run_experiment", {**mine, "experiment": "reproduce"}, "cap_a", actor="sender").allowed
    assert not broker.authorize("read_results", mine, "cap_a", actor="receiver").allowed
    assert broker.authorize("run_experiment", {**mine, "experiment": "reproduce"}, "cap_a", actor="receiver").allowed
    assert not broker.authorize("run_experiment", {**mine, "experiment": "sil_simulator_local"}, "cap_a", actor="receiver").allowed


def test_a_busy_model_is_called_again_and_a_refused_key_is_not():
    class Busy(MockProvider):
        def __init__(self, code, times):
            super().__init__()
            self.code, self.times, self.calls = code, times, 0

        def complete(self, messages, tools, *, timeout_s):
            self.calls += 1
            if self.calls <= self.times:
                raise urllib.error.HTTPError("https://example.invalid", self.code, "no", {}, None)
            return super().complete(messages, tools, timeout_s=timeout_s)

    capsule = load_capsule_dir(CUT_IN)
    assert run_agents(capsule, Busy(429, 2), wait=lambda s: None).diagnosis.primary_layer == "control"
    refused = Busy(401, 99)
    with pytest.raises(AgentLimitError, match="401"):
        run_agents(capsule, refused, wait=lambda s: None)
    assert refused.calls == 1


def test_bedrock_says_why_it_failed_and_does_not_retry_a_denied_model():
    from botocore.exceptions import ClientError

    class FakeClient:
        def __init__(self, code):
            self.code, self.calls = code, 0

        def converse(self, **kwargs):
            self.calls += 1
            assert "temperature" not in kwargs["inferenceConfig"]
            raise ClientError({"Error": {"Code": self.code, "Message": "model is not available"}}, "Converse")

    capsule = load_capsule_dir(CUT_IN)
    for code, calls, waits in (("AccessDeniedException", 1, []), ("ThrottlingException", 3, [15.0, 30.0])):
        provider = BedrockProvider("us.anthropic.test", "us-east-2")
        client = FakeClient(code)
        provider._client = lambda timeout_s, client=client: client
        waited = []
        with pytest.raises(AgentLimitError, match=f"Bedrock {code}: model is not available"):
            run_agents(capsule, provider, wait=waited.append)
        assert client.calls == calls
        assert waited == waits  # a per-minute quota is not over a second later


def test_bedrock_calls_are_spaced_to_the_requests_per_minute_quota():
    now, slept = [0.0], []
    provider = BedrockProvider("us.anthropic.test", "us-east-2", max_rpm=5, clock=lambda: now[0], sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))

    class Answer:
        def converse(self, **kwargs):
            now[0] += 2  # the model takes 2 s
            return {"output": {"message": {"role": "assistant", "content": [{"text": "ok"}]}}, "stopReason": "end_turn", "usage": {"inputTokens": 1, "outputTokens": 1}}

    provider._client = lambda timeout_s: Answer()
    for _ in range(3):
        provider.complete([{"role": "user", "content": "x"}], [], timeout_s=60)
    assert slept == [10.0, 10.0]  # 12 s between starts, 2 of them spent in the call


def test_numbers_may_be_rounded_but_not_invented():
    assert is_known("3.4", {"3.351"}) and is_known("3", {"9.9"})
    assert not is_known("3.5", {"3.351"}) and not is_known("12", {"9.9"})


def test_bedrock_gets_parallel_tool_results_in_one_message():
    calls = [{"id": f"call-{i}", "name": "read_results", "arguments": {}} for i in (1, 2)]
    messages = [{"role": "user", "content": "go"}, {"role": "assistant", "content": None, "tool_calls": calls},
                *({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": "{}"} for c in calls)]
    sent = bedrock_converse_kwargs(messages, [], "anthropic.test")["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    assert len(sent[2]["content"]) == 2


def test_experiments_reproduce_the_failure_and_find_the_brake():
    capsule = load_capsule_dir(CUT_IN)
    found = Experiments(capsule).finish()
    assert found["reproduce"]["status"] == "supported"
    assert found["remove_brake"]["status"] == "supported"
    assert found["replay_software"]["status"] == "rejected"
    assert conclude(capsule.result, found).primary_layer == "control"


def test_without_a_reproduction_no_layer_is_named():
    capsule = load_capsule_dir(CUT_IN)
    experiments = Experiments(capsule, limit=0)
    found = experiments.finish()
    assert "limit" in found["reproduce"]["evidence"]["not_run"]
    assert conclude(capsule.result, found).primary_layer == "none"
    good = Experiments(capsule)
    other = good.run("reproduce")
    other["sil_conditions"] = {**other["sil_conditions"], "contact_shift_s": 0.3}
    assert judge("remove_brake", good.run("remove_brake"), other) == "inconclusive"


def test_a_car_seen_early_and_then_hidden_is_a_perception_case():
    assert diagnose_capsule(load_capsule_dir(CARLA_HIDDEN)).primary_layer == "perception"


def test_without_esmini_the_experiments_stop_instead_of_switching_quietly(monkeypatch):
    monkeypatch.delenv("HANDOFF_SIM_BACKEND")
    monkeypatch.setenv("ESMINI_LIB_PATH", "missing.dll")
    with pytest.raises(SimulatorMissing, match="HANDOFF_SIM_BACKEND=python"):
        Experiments(load_capsule_dir(FIXTURES / "capsules_esmini" / "cut_in_gap_m_10_seed0"))
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")
    assert default_backend() == "python"


def test_a_capsule_from_the_python_world_is_reproduced_there_even_with_esmini_set(monkeypatch):
    monkeypatch.delenv("HANDOFF_SIM_BACKEND")
    monkeypatch.setenv("ESMINI_LIB_PATH", "esminiLib.dll")  # in esmini the same conditions do not crash
    assert Experiments(load_capsule_dir(CUT_IN)).backend == "python"


@pytest.mark.parametrize("folder", sorted((FIXTURES / "capsules_esmini").iterdir()), ids=lambda f: f.name)
def test_the_esmini_eval_set_reproduces_on_esmini(folder, monkeypatch):
    monkeypatch.delenv("HANDOFF_SIM_BACKEND")
    if not Path(os.environ.get("ESMINI_LIB_PATH") or "missing").is_file():
        pytest.skip("needs ESMINI_LIB_PATH")
    experiments = Experiments(load_capsule_dir(folder))
    assert experiments.backend == "esmini"
    found = experiments.finish()
    assert not experiments.needed or found["reproduce"]["status"] == "supported"


@pytest.mark.parametrize("folder", sorted((FIXTURES / "carla").iterdir()), ids=lambda f: f.name)
def test_a_carla_failure_is_reproduced_on_esmini(folder, monkeypatch):
    monkeypatch.delenv("HANDOFF_SIM_BACKEND")
    if not Path(os.environ.get("ESMINI_LIB_PATH") or "missing").is_file():
        pytest.skip("needs ESMINI_LIB_PATH")
    assert default_backend() == "esmini"
    capsule = load_capsule_dir(folder)
    found = Experiments(capsule).finish()
    assert found["reproduce"]["status"] == "supported"
    assert conclude(capsule.result, found).primary_layer == json.loads((folder / "expected.json").read_text())["primary_layer"]


def test_the_case_survives_a_model_that_fails(tmp_path):
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    services.provider = Edited(_number, times=99)
    key = submit(services, load_capsule_dir(CUT_IN))["capsule_key"]
    assert process_one(services)
    client = TestClient(create_app(services))
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["status"] == "diagnosed"
    assert view["diagnoses"]["agent"]["primary_layer"] == "failed"
    assert view["diagnoses"]["agent"]["meta"]["rejections"] == 5
    assert view["diagnoses"]["rules"]["primary_layer"] == view["diagnoses"]["experiments"]["primary_layer"] == "control"
    page = client.get(f"/v1/capsules/{key}/handoff").text
    assert "에이전트가 답을 내지 못했다" in page and "테스트팀 조사 에이전트가 넘긴 것" in page  # the sender had finished
    assert view["investigation"]["suspicions"][0]["experiment"] == "remove_brake"
    assert json.loads(services.objects.get_bytes(f"demo/{key}/investigation.json"))["evidence"]


def _lone_record(tmp_path):
    """A SIL record from another simulator, without its local run."""
    sil = json.loads((FIXTURES / "fidelity" / "cut_in_sil_python.json").read_text(encoding="utf-8"))
    local = json.loads((FIXTURES / "fidelity" / "cut_in_local_python.json").read_text(encoding="utf-8"))
    sil["simulator"] = local["simulator"] = "carla (test)"
    (tmp_path / "sil.json").write_text(json.dumps(sil), encoding="utf-8")
    return tmp_path / "sil.json", sil, local


def test_a_person_approves_the_run_on_the_test_teams_simulator(tmp_path):
    path, sil, local = _lone_record(tmp_path)
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    key = submit(services, capsule_from_sil_run(path))["capsule_key"]
    process_one(services)
    client, url = TestClient(create_app(services)), f"/v1/capsules/{key}/sil-simulator"
    before = client.get(f"/v1/capsules/{key}").json()
    assert before["experiments"]["sil_simulator_local"]["status"] == "waiting_for_approval"

    assert client.post(f"{url}/result", json=local).status_code == 409
    assert client.post(f"{url}/decision", json={"approved": True, "by": "dev"}, headers={"x-tenant": "other"}).status_code == 404
    approved = client.post(f"{url}/decision", json={"approved": True, "by": "dev"}).json()["experiments"]["sil_simulator_local"]
    assert approved["decided_by"] == "dev" and approved["evidence"]["command"].endswith("run cut_in local --backend carla")
    assert client.post(f"{url}/decision", json={"approved": False, "by": "dev"}).status_code == 409

    assert client.post(f"{url}/result", json=sil).status_code == 422  # not the ideal conditions
    assert client.post(f"{url}/result", json={"hello": 1}).status_code == 422
    collided = {**local, "verdict": "FAIL", "contact_s": 4.0, "contact_speed_mps": 3.0}
    after = client.post(f"{url}/result", json=collided).json()
    assert after["experiments"]["sil_simulator_local"]["status"] == "supported"
    assert after["diagnoses"]["experiments"]["primary_layer"] == "environment"
    assert after["diagnoses"]["rules"] == before["diagnoses"]["rules"]
    audit = client.get(f"/v1/capsules/{key}/audit").json()["entries"]
    assert any(row["tool_name"] == "Approval" and row["reason"] == "dev: approved" for row in audit)


def test_the_laptop_commands_keep_the_case_between_calls(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HANDOFF_VAR_DIR", str(tmp_path / "var"))
    monkeypatch.delenv("HANDOFF_LLM_PROVIDER", raising=False)
    path, _, local = _lone_record(tmp_path)
    assert main(["investigate", str(path)]) == 0
    key = capsys.readouterr().out.split("`")[1]
    assert main(["decide", key, "approve", "--by", "dev"]) == 0
    (tmp_path / "back.json").write_text(json.dumps(local), encoding="utf-8")
    assert main(["result", key, str(tmp_path / "back.json")]) == 0
    capsys.readouterr()
    assert main(["handoff", key]) == 0
    page = capsys.readouterr().out
    assert "승인 대기" not in page and "**아님** (dev)" in page
    assert main(["handoff", "cap_none"]) == 1
