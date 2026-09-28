"""The web server. Start it with: python -m app"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import saved
from .agent import Agent
from .charts import build_chart
from .engine import DataError, Engine
from .providers import check_connection, from_env
from .reports import STATIC, file_name, make_report, render
from .sample import load_sample

ROOT = Path(__file__).resolve().parent.parent
MAX_UPLOAD = 100 * 1024 * 1024
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
BUSY = "The analyst is still working on the last question."


def load_key() -> None:
    load_dotenv(ROOT / ".env", override=True)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        os.environ.pop("ANTHROPIC_API_KEY", None)  # an empty key would hide a sign-in


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=8_000)


class Sql(BaseModel):
    sql: str = Field(min_length=1, max_length=50_000)


class ChartRequest(Sql):
    type: str
    title: str = Field(max_length=200)
    x: str | None = None
    y: str
    series: str | None = None
    unit: str | None = None


class Section(BaseModel):
    heading: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=10_000)
    chart_id: str | None = None


class ReportRequest(BaseModel):
    title: str = Field(max_length=200)
    summary: str = Field(default="", max_length=10_000)
    sections: list[Section] = Field(min_length=1, max_length=50)


class Workspace:
    """Everything the one local user has open. It lives in memory only."""

    def __init__(self, connect: Callable[[], Any]) -> None:
        self.engine = Engine()
        self.charts: dict[str, dict] = {}
        self.reports: dict[str, dict] = {}
        self.agent = Agent(self.engine, self.charts, self.save_report, connect)
        self.busy = threading.Lock()

    def save_report(self, title: str, summary: str, sections: list[dict]) -> dict:
        report_id = uuid.uuid4().hex[:10]
        sources = [f"{t.name} ({t.rows:,} rows)" for t in self.engine.tables.values()]
        report = make_report(report_id, title, summary, sections, sources)
        self.reports[report_id] = report
        return {"id": report_id, "title": report["title"]}

    def state(self) -> dict:
        tables = list(self.engine.tables.values())
        return {
            "tables": [t.as_dict() for t in tables],
            "saved": saved.available({t.name for t in tables if t.sample}),
        }


def create_app(connect: Callable[[], Any] = from_env, sample: bool = True) -> FastAPI:
    workspace = Workspace(connect)
    if sample:
        load_sample(workspace.engine)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        workspace.engine.close()

    app = FastAPI(
        title="Spill the Tea", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.state.workspace = workspace

    @app.middleware("http")
    async def only_this_app(request: Request, call_next):
        """Stop other websites open in the browser from reaching this server."""
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        name = host if host.endswith("]") else host.rsplit(":", 1)[0]
        if name not in LOCAL_HOSTS or (origin and urlsplit(origin).netloc != host):
            return JSONResponse({"detail": "This app only answers its own page."}, 403)
        return await call_next(request)

    @app.exception_handler(DataError)
    async def data_error(_: Request, error: DataError):
        return JSONResponse({"detail": str(error)}, 400)

    @app.get("/")
    def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/state")
    def state():
        return workspace.state()

    @app.get("/api/connection")
    def connection():
        load_key()
        return check_connection(connect)

    @app.post("/api/upload")
    def upload(file: UploadFile):
        if file.size and file.size > MAX_UPLOAD:
            raise HTTPException(413, "The file is larger than 100 MB.")
        tables = workspace.engine.load_file(file.filename or "data", file.file.read())
        return {"added": [t.name for t in tables], **workspace.state()}

    @app.delete("/api/tables/{name}")
    def remove(name: str):
        workspace.engine.drop(name)
        return workspace.state()

    @app.get("/api/tables/{name}/profile")
    def profile(name: str):
        return workspace.engine.profile(name)

    @app.post("/api/sql")
    def sql(body: Sql):
        return workspace.engine.query(body.sql, max_rows=1_000).as_dict()

    @app.post("/api/chart")
    def chart(body: ChartRequest):
        made = build_chart(workspace.engine, **body.model_dump())
        workspace.charts[made["id"]] = made
        return made

    @app.post("/api/saved/{saved_id}")
    def run_saved(saved_id: str):
        item = saved.find(saved_id)
        if item is None:
            raise HTTPException(404, "There is no such saved question.")
        charts = [build_chart(workspace.engine, **spec) for spec in item["charts"]]
        workspace.charts.update({c["id"]: c for c in charts})
        return {"question": item["question"], "charts": charts}

    @app.post("/api/ask")
    def ask(body: Question):
        def stream() -> Iterator[str]:
            # Taken here, not before, so a page that closes early cannot leave it held.
            if not workspace.busy.acquire(blocking=False):
                yield json.dumps({"type": "error", "message": BUSY}) + "\n"
                return
            try:
                for event in workspace.agent.ask(body.question):
                    yield json.dumps(event, ensure_ascii=False) + "\n"
            finally:
                workspace.busy.release()

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    @app.post("/api/reset")
    def reset():
        if not workspace.busy.acquire(blocking=False):
            raise HTTPException(409, BUSY)
        try:
            workspace.agent.reset()
        finally:
            workspace.busy.release()
        return {"ok": True}

    @app.post("/api/reports")
    def new_report(body: ReportRequest):
        sections = []
        for section in body.sections:
            if section.chart_id and section.chart_id not in workspace.charts:
                raise HTTPException(404, "One of the charts no longer exists. Remove it first.")
            sections.append(
                {
                    "heading": section.heading,
                    "body": section.body,
                    "chart": workspace.charts[section.chart_id] if section.chart_id else None,
                }
            )
        return workspace.save_report(body.title, body.summary, sections)

    @app.get("/reports/{report_id}")
    def view_report(report_id: str, download: bool = False):
        report = workspace.reports.get(report_id)
        if report is None:
            raise HTTPException(404, "This report is gone. Reports are kept until the app stops.")
        headers = {}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{file_name(report["title"])}"'
        return HTMLResponse(render(report), headers=headers)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
