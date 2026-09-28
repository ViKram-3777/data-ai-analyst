import json
import re

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.saved import SAVED

from .fake_claude import FakeClaude, call, reply, text


@pytest.fixture(scope="module")
def app():
    return create_app()


@pytest.fixture
def web(app):
    return TestClient(app, base_url="http://localhost:8321")


def test_page_and_state(web):
    assert "Spill the Tea" in web.get("/").text
    state = web.get("/api/state").json()
    assert {t["name"] for t in state["tables"]} == {"orders", "products", "stores"}
    assert len(state["saved"]) == len(SAVED)


def test_sample_findings_are_in_the_data(web):
    def rows(sql):
        return web.post("/api/sql", json={"sql": sql}).json()["rows"]

    change = dict(rows(SAVED[0]["charts"][1]["sql"]))
    assert change["Harbour"] < -15 and all(v > -5 for k, v in change.items() if k != "Harbour")
    margin = {(m, c): v for m, c, v in rows(SAVED[1]["charts"][0]["sql"])}
    assert margin["2025-08-01", "App"] - margin["2025-09-01", "App"] > 8


@pytest.mark.parametrize("saved_id", [s["id"] for s in SAVED])
def test_saved_questions(web, saved_id):
    response = web.post(f"/api/saved/{saved_id}")
    assert response.status_code == 200 and response.json()["charts"]


def test_other_sites_are_refused(web):
    assert web.get("/api/state", headers={"host": "evil.example"}).status_code == 403
    assert web.post("/api/reset", headers={"origin": "https://evil.example"}).status_code == 403
    assert web.post("/api/reset", headers={"origin": "http://localhost:9999"}).status_code == 403
    assert web.post("/api/reset", headers={"origin": "http://localhost:8321"}).status_code == 200


def test_errors_are_readable(web):
    response = web.post("/api/sql", json={"sql": "DROP TABLE orders"})
    assert response.status_code == 400 and "read-only" in response.json()["detail"]
    assert web.post("/api/upload", files={"file": ("a.pdf", b"x")}).status_code == 400
    assert web.get("/api/tables/nope/profile").status_code == 400
    assert web.get("/reports/nope").status_code == 404


def test_upload_then_remove(web):
    state = web.post("/api/upload", files={"file": ("Mine.csv", b"a,b\n1,2\n")}).json()
    assert state["added"] == ["mine"]
    assert web.get("/api/tables/mine/profile").json()["rows"] == 1
    assert "mine" not in {t["name"] for t in web.delete("/api/tables/mine").json()["tables"]}


def test_report_is_one_safe_file(web):
    attack = "</script><script>alert(1)</script>"
    sql = f"SELECT '{attack}' AS name, 5 AS n"
    chart = web.post("/api/chart", json={"sql": sql, "type": "bar", "title": attack, "x": "name", "y": "n"}).json()
    made = web.post(
        "/api/reports",
        json={"title": f"Q4 {attack}", "summary": "S", "sections": [{"body": "Note", "chart_id": chart["id"]}]},
    ).json()
    response = web.get(f"/reports/{made['id']}?download=true")
    page = response.text
    assert response.headers["content-disposition"].startswith('attachment; filename="q4-')
    assert "alert(1)</script>" not in page
    assert not re.search(r'(src|href)="|url\("?(/|http)', page)  # nothing is loaded from elsewhere
    data = json.loads(re.search(r'id="report-data">(.*?)</script>', page, re.S).group(1))
    assert data["sections"][0]["chart"]["rows"] == [[attack, 5]]
    missing = {"title": "x", "sections": [{"chart_id": "gone"}]}
    assert web.post("/api/reports", json=missing).status_code == 404


def test_asking_streams_events():
    fake = FakeClaude(
        reply(call("run_sql", "c1", purpose="Count", sql="SELECT count(*) FROM orders")), reply(text("Many."))
    )
    web = TestClient(create_app(fake.connect), base_url="http://localhost:8321")
    assert web.get("/api/connection").json()["ready"]
    lines = web.post("/api/ask", json={"question": "How many orders?"}).text.splitlines()
    assert [json.loads(line)["type"] for line in lines] == ["step", "step_done", "text", "done"]
    fake.close()
