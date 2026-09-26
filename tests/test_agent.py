import pytest

from app.agent import MAX_ROUNDS, Agent
from app.engine import Engine
from app.providers import Claude, check_connection

from .fake_claude import FakeClaude, call, failure, reply, text, tool_results


@pytest.fixture
def run():
    """Start an agent with a scripted Claude. Returns (agent, fake, reports)."""
    engine, opened = Engine(), []
    engine.load_file("sales.csv", b"shop,amount\nA,10\nB,30\n")

    def start(*script):
        fake, reports = FakeClaude(*script), []
        opened.append(fake)

        def save(title, summary, sections):
            reports.append({"title": title, "summary": summary, "sections": sections})
            return {"id": "r1", "title": title}

        return Agent(engine, {}, save, fake.connect), fake, reports

    yield start
    for fake in opened:
        fake.close()
    engine.close()


def kinds(events):
    return [e["type"] for e in events]


def test_question_to_report(run):
    by_shop = "SELECT shop, sum(amount) AS total FROM sales GROUP BY 1 ORDER BY 2 DESC"

    def write_report(request):
        import json

        chart_id = json.loads(tool_results(request)[0]["content"])["chart_id"]
        section = {"heading": "Shops", "body": "B leads.", "chart_id": chart_id}
        return reply(call("create_report", "c4", title="Shops", summary="B leads.", sections=[section]))

    agent, fake, reports = run(
        reply(call("profile_table", "c1", table="sales"), call("run_sql", "c2", purpose="Total", sql=by_shop)),
        reply(call("create_chart", "c3", title="By shop", type="bar", sql=by_shop, x="shop", y="total", series=None, unit="$")),
        write_report,
        reply(text("**B** sold the most: $30.")),
    )
    events = list(agent.ask("Which shop sells most?"))
    assert kinds(events) == (
        ["step", "step_done"] * 2 + ["step", "step_done", "chart"] + ["step", "step_done", "report"] + ["text", "done"]
    )
    assert all(e["ok"] for e in events if e["type"] == "step_done")

    first, second = fake.requests[0], fake.requests[1]
    assert first["model"] == "claude-opus-5-5" and first["fallbacks"] == "default"
    assert '"sales" (2 rows): "shop" VARCHAR, "amount" BIGINT' in first["messages"][0]["content"]
    assert [r["tool_use_id"] for r in tool_results(second)] == ["c1", "c2"]  # both in one message
    assert '[["B",30],["A",10]]' in tool_results(second)[1]["content"]
    assert reports[0]["sections"][0]["chart"]["title"] == "By shop"


def test_failed_query_goes_back_to_the_model(run):
    agent, fake, _ = run(
        reply(call("run_sql", "c1", purpose="Try", sql="SELECT nope FROM sales")),
        reply(call("run_sql", "c2", purpose="Fix", sql="DELETE FROM sales")),
        reply(text("Sorry.")),
    )
    events = list(agent.ask("?"))
    assert [e["ok"] for e in events if e["type"] == "step_done"] == [False, False]
    assert tool_results(fake.requests[1])[0]["is_error"] and "nope" in tool_results(fake.requests[1])[0]["content"]
    assert "read-only" in tool_results(fake.requests[2])[0]["content"]


def test_bad_tool_calls_do_not_crash(run):
    agent, fake, _ = run(
        reply(call("run_sql", "c1"), call("made_up", "c2"), call("create_report", "c3", title="x")),
        reply(text("Done.")),
    )
    assert kinds(agent.ask("?"))[-2:] == ["text", "done"]
    assert all(r["is_error"] for r in tool_results(fake.requests[1]))


def test_history_only_grows_and_tables_are_sent_again_when_changed(run):
    agent, fake, _ = run(reply(text("One.")), reply(text("Two.")), reply(text("Three.")))
    list(agent.ask("First"))
    list(agent.ask("Second"))
    assert fake.requests[1]["messages"][0] == fake.requests[0]["messages"][0]
    assert fake.requests[1]["messages"][-1]["content"] == "Second"
    agent.engine.load_file("new.csv", b"z\n1\n")
    list(agent.ask("Third"))
    assert '"new" (1 rows)' in fake.requests[2]["messages"][-1]["content"]


def test_last_round_has_no_tools(run):
    step = reply(call("run_sql", "c", purpose="Again", sql="SELECT 1"))
    agent, fake, _ = run(*[step] * (MAX_ROUNDS - 1), reply(text("What I have.")))
    events = list(agent.ask("?"))
    assert kinds(events)[-2:] == ["text", "done"]
    assert [r["tool_choice"]["type"] for r in fake.requests] == ["auto"] * (MAX_ROUNDS - 1) + ["none"]
    assert "last round" in fake.requests[-1]["messages"][-1]["content"][-1]["text"]


@pytest.mark.parametrize(
    "ending, words",
    [
        (failure(401, "bad key"), "did not accept the API key"),
        (failure(403, "no"), "not allowed"),
        (failure(429, "slow down"), "rate limit"),
        (failure(400, "Your credit balance is too low"), "credit balance is too low"),
        (failure(529, "Overloaded"), "529"),
        (reply(stop="refusal"), "declined"),
        (reply(text("Half an ans"), stop="max_tokens"), "cut off"),
    ],
)
def test_failures_are_explained_and_forgotten(run, ending, words):
    agent, fake, _ = run(
        reply(call("run_sql", "c1", purpose="Go", sql="SELECT 1")), ending, reply(text("Fine."))
    )
    events = list(agent.ask("Breaks"))
    assert words in next(e["message"] for e in events if e["type"] == "error")
    assert agent.messages == []
    list(agent.ask("Works"))
    sent = fake.requests[-1]["messages"]
    assert len(sent) == 1 and "<tables>" in sent[0]["content"] and "Breaks" not in sent[0]["content"]


def test_closing_the_page_midway_drops_the_question(run):
    agent, _, _ = run(reply(call("run_sql", "c1", purpose="Go", sql="SELECT 1")))
    stream = agent.ask("?")
    next(stream)
    stream.close()
    assert agent.messages == []


def test_connection_check(run):
    _, fake, _ = run()
    assert check_connection(fake.connect)["ready"]

    def no_key():
        raise TypeError("Could not resolve authentication method")

    assert check_connection(lambda: Claude(no_key))["reason"] == "missing"
