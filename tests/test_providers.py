"""Gemini and the other chat services. Claude is covered by test_agent.py."""

import json

import pytest

from app import providers
from app.agent import MAX_ROUNDS, TOOLS, Agent
from app.engine import Engine
from app.providers import SERVICES, ChatService, Claude, ModelError, check_connection, from_env

from .fake_chat import FakeChat, call, failure, reply


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    for name in ("ANALYST_PROVIDER", "ANALYST_MODEL", "ANALYST_EFFORT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    waits = []
    monkeypatch.setattr(providers.time, "sleep", waits.append)
    return waits


@pytest.fixture
def run():
    engine, opened = Engine(), []
    engine.load_file("sales.csv", b"shop,amount\nA,10\nB,30\n")

    def start(*script, name="gemini", **options):
        fake = FakeChat(*script, **options)
        opened.append(fake)
        save = lambda title, summary, sections: {"id": "r1", "title": title}  # noqa: E731
        return Agent(engine, {}, save, lambda: fake.connect(name)), fake

    yield start
    for fake in opened:
        fake.close()
    engine.close()


def error_in(events):
    return next(e["message"] for e in events if e["type"] == "error")


def test_a_question_with_queries_and_a_chart(run):
    by_shop = "SELECT shop, sum(amount) AS total FROM sales GROUP BY 1 ORDER BY 2 DESC"
    agent, fake = run(
        reply(None, call("profile_table", "c1", table="sales"), call("run_sql", "c2", purpose="Total", sql=by_shop)),
        # Optional values may be left out, or written as the word null.
        reply("", call("create_chart", "c3", title="By shop", type="bar", sql=by_shop, x="shop", y="total", series="NULL")),
        reply("**B** sold the most: 30."),
    )
    events = list(agent.ask("Which shop sells most?"))
    assert [e["type"] for e in events] == ["step", "step_done"] * 3 + ["chart", "text", "done"]
    assert all(e["ok"] for e in events if e["type"] == "step_done")

    first, second = fake.requests[:2]
    assert first["model"] == "gemini-3.8-flash" and fake.headers[0]["Authorization"] == "Bearer test-key"
    assert [m["role"] for m in first["messages"]] == ["system", "user"]
    assert [m["role"] for m in second["messages"]] == ["system", "user", "assistant", "tool", "tool"]
    assert [m["tool_call_id"] for m in second["messages"][3:]] == ["c1", "c2"]
    assert '[["B",30],["A",10]]' in second["messages"][4]["content"]


def test_tools_are_sent_in_the_simple_form(run):
    agent, fake = run(reply("Hi."))
    list(agent.ask("?"))
    sent = fake.requests[0]["tools"]
    assert [t["function"]["name"] for t in sent] == [t["name"] for t in TOOLS]
    assert not any(word in json.dumps(sent) for word in ("additionalProperties", "strict", '"null"'))
    chart = sent[2]["function"]["parameters"]
    assert chart["required"] == ["title", "type", "sql", "y"]
    assert chart["properties"]["series"]["type"] == "string"


def test_a_failed_query_goes_back_to_the_model(run):
    agent, fake = run(
        reply(None, call("run_sql", "c1", purpose="Try", sql="SELECT nope FROM sales")), reply("Sorry.")
    )
    list(agent.ask("?"))
    sent = fake.requests[1]["messages"][-1]["content"]
    assert sent.startswith("Error: ") and "nope" in sent


def test_broken_arguments_do_not_crash(run):
    broken = call("run_sql", "c1")
    broken["function"]["arguments"] = '{"sql": "SELE'
    agent, fake = run(reply(None, broken), reply("Done."))
    assert [e["type"] for e in agent.ask("?")][-2:] == ["text", "done"]
    assert fake.requests[1]["messages"][2]["tool_calls"][0]["function"]["arguments"] == "{}"


def test_last_round_has_no_tools(run):
    step = reply(None, call("run_sql", "c", purpose="Again", sql="SELECT 1"))
    agent, fake = run(*[step] * (MAX_ROUNDS - 1), reply("What I have."))
    assert list(agent.ask("?"))[-2]["text"] == "What I have."
    assert [r["tool_choice"] for r in fake.requests] == ["auto"] * (MAX_ROUNDS - 1) + ["none"]
    assert "last round" in fake.requests[-1]["messages"][-1]["content"]


def test_small_services_get_shorter_results(run):
    sql = "SELECT repeat('x', 100) AS t FROM range(200)"
    for name, shortened in (("gemini", False), ("ollama", True)):
        agent, fake = run(reply(None, call("run_sql", "c1", purpose="Go", sql=sql)), reply("Ok."), name=name)
        list(agent.ask("?"))
        assert ("Only the first" in fake.requests[1]["messages"][-1]["content"]) is shortened


def test_waits_out_a_short_limit(run, settings):
    agent, _ = run(failure(429, "Slow down", retry_after="7"), failure(503, "Busy"), reply("Fine."))
    assert list(agent.ask("?"))[0]["text"] == "Fine."
    assert settings == [7.0, 4.0]


@pytest.mark.parametrize(
    "ending, words",
    [
        ([failure(429, "Daily limit", retry_after="3600")], "limit was reached"),
        ([failure(429, "Again")] * 3, "limit was reached"),
        ([failure(400, "API key not valid.")], "did not accept your API key"),
        ([failure(401, "No")], "did not accept your API key"),
        ([failure(404, "No such model")], "does not offer the model gemini-3.8-flash"),
        ([failure(400, "Odd request")], "Odd request"),
        ([reply(None)], "empty answer"),
        ([{"choices": []}], "empty answer"),
        ([reply("Half an ans", stop="length")], "cut off"),
        ([reply(None, stop="content_filter")], "Gemini declined"),
    ],
)
def test_failures_are_explained_and_forgotten(run, ending, words):
    agent, _ = run(reply(None, call("run_sql", "c1", purpose="Go", sql="SELECT 1")), *ending)
    assert words in error_in(agent.ask("Breaks"))
    assert agent.messages == []


def test_changing_the_model_starts_a_new_history(run, monkeypatch):
    agent, fake = run(reply("One."), reply("Two."))
    list(agent.ask("First"))
    monkeypatch.setenv("ANALYST_MODEL", "other-model")
    list(agent.ask("Second"))
    sent = fake.requests[1]
    assert sent["model"] == "other-model" and len(sent["messages"]) == 2
    assert "<tables>" in sent["messages"][1]["content"]


def test_connection_check(run, monkeypatch):
    _, fake = run()
    assert check_connection(fake.connect) == {
        "ready": True, "reason": None, "message": "", "provider": "Gemini", "model": "gemini-3.8-flash",
    }
    fake.models = failure(400, "API key not valid.")
    assert check_connection(fake.connect)["reason"] == "rejected"
    fake.models = failure(500, "Oops")
    assert check_connection(fake.connect)["reason"] == "unavailable"
    monkeypatch.setenv("GEMINI_API_KEY", " ")
    assert check_connection(fake.connect)["reason"] == "missing"
    nowhere = ChatService(SERVICES["ollama"], "http://127.0.0.1:9")
    assert check_connection(lambda: nowhere)["reason"] == "offline"


def test_ollama_needs_no_key_but_needs_the_model(run):
    _, fake = run(models={"data": [{"id": "llama3.2:3b"}]})
    result = check_connection(lambda: fake.connect("ollama"))
    assert result["reason"] == "no_model" and "ollama pull qwen3:4b" in result["message"]
    assert "Authorization" not in fake.headers[-1]


def test_the_setting_picks_the_provider(monkeypatch):
    assert isinstance(from_env(), Claude)
    for name, service in SERVICES.items():
        monkeypatch.setenv("ANALYST_PROVIDER", name.upper())
        assert from_env().label == service.label
    monkeypatch.setenv("ANALYST_PROVIDER", "gemni")
    with pytest.raises(ModelError, match="gemni"):
        from_env()
    assert check_connection()["reason"] == "setting"
