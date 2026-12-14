"""The case agent's chat answers from the case record and offers the actions of the user's turn."""

from handoff import chat
from handoff.llm import LLMResult
from tests.test_codeflow import case  # noqa: F401  (fixture)


def ask(client, key, role, *questions):
    messages = []
    out = client.post(f"/v1/capsules/{key}/chat", json={"role": role, "messages": messages}).json()
    replies = [out]
    for q in questions:
        messages += [{"role": "assistant", "content": out["reply"]}, {"role": "user", "content": q}]
        out = client.post(f"/v1/capsules/{key}/chat", json={"role": role, "messages": messages}).json()
        replies.append(out)
    return replies


def test_greeting_and_answers_come_from_the_case(case):  # noqa: F811
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    hello, fix, why, numbers = ask(client, key, "dev", "어디를 고쳐야 해?", "왜 SIL에서만 부딪혔어?", "결과 수치 알려줘")
    assert "충돌" in hello["reply"] and "개발팀" in hello["reply"]
    assert "IN_PATH_M" in fix["reply"] and "1.8 → 2.6" in fix["reply"]
    assert "브레이크" in why["reply"]
    assert "m" in numbers["reply"] and "FAIL" in numbers["reply"]
    assert {a["id"] for a in fix["actions"]} >= {"apply", "code"}
    code = next(a for a in fix["actions"] if a["id"] == "code")  # opens the suspect line, and says which
    assert code["label"] == "stack.py 19줄 보기" and code["target"] == {"path": "sil-failure-platform/fidelity/stack.py", "line": 19}
    assert hello["model"] == "mock"


def test_actions_follow_the_team(case):  # noqa: F811
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    test_side = ask(client, key, "test")[0]
    assert "apply" not in {a["id"] for a in test_side["actions"]}
    assert client.post(f"/v1/capsules/{key}/chat", json={"role": "boss", "messages": []}).status_code == 422
    assert client.post("/v1/capsules/nope/chat", json={"role": "dev", "messages": []}).status_code == 404


def test_a_real_model_gets_the_case_as_context(case, monkeypatch):  # noqa: F811
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    seen = {}

    class Model:
        name = "us.anthropic.claude-opus-4-6"

        def complete(self, messages, tools, *, timeout_s):
            seen["messages"] = messages
            return LLMResult(content="IN_PATH_M을 2.6으로 바꾸세요.")

    services = client.app.state.services
    monkeypatch.setattr(services, "provider", Model())
    out = client.post(f"/v1/capsules/{key}/chat", json={"role": "dev", "messages": [{"role": "user", "content": "뭘 고쳐?"}]}).json()
    assert out["reply"] == "IN_PATH_M을 2.6으로 바꾸세요." and out["model"] == Model.name
    system = seen["messages"][0]["content"]
    assert seen["messages"][0]["role"] == "system" and "IN_PATH_M" in system and "개발팀" in system
    assert seen["messages"][-1] == {"role": "user", "content": "뭘 고쳐?"}


def test_topic_routing():
    assert chat._topic("어떻게 고쳐?") == "fix"
    assert chat._topic("왜 충돌했어") == "cause"
    assert chat._topic("다음에 뭐 해?") == "next"

