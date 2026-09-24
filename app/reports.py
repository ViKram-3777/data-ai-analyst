"""Writes a report as one HTML file that needs nothing else to open."""

from __future__ import annotations

import base64
import datetime as dt
import html
import json
import re
from functools import lru_cache
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
FONT = "work-sans-latin-wght-normal.woff2"


def make_report(
    report_id: str, title: str, summary: str, sections: list[dict], sources: list[str]
) -> dict:
    return {
        "id": report_id,
        "title": title.strip() or "Untitled report",
        "summary": summary,
        "sections": sections,
        "sources": sources,
        "created": dt.datetime.now().strftime("%d %B %Y, %H:%M").lstrip("0"),
    }


@lru_cache
def _font() -> str:
    data = (STATIC / "fonts" / FONT).read_bytes()
    return "data:font/woff2;base64," + base64.b64encode(data).decode("ascii")


def render(report: dict) -> str:
    css = (STATIC / "base.css").read_text("utf-8") + (STATIC / "report.css").read_text("utf-8")
    css = css.replace(f"/static/fonts/{FONT}", _font())
    script = (STATIC / "viz.js").read_text("utf-8")
    # "<" is escaped so that no value in the data can close the script element.
    data = json.dumps(report, ensure_ascii=False).replace("<", "\\u003c")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(report["title"])}</title>
<style>
{css}
</style>
</head>
<body class="report-page">
<main id="report"></main>
<script type="application/json" id="report-data">{data}</script>
<script>
{script}
Viz.report(
  document.getElementById("report"),
  JSON.parse(document.getElementById("report-data").textContent)
);
</script>
</body>
</html>
"""


def file_name(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
    return f"{slug or 'report'}.html"
