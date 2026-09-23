"""Turns a query result into a checked chart the page knows how to draw."""

from __future__ import annotations

import uuid
from typing import Any

from .engine import DataError, Engine, kind_of

CHART_TYPES = ("bar", "line", "scatter", "number")
MAX_SERIES = 6
MAX_SCATTER_SERIES = 3  # past this, mixed dots cannot be told apart by colour
MAX_POINTS = {"bar": 60, "line": 2_000, "scatter": 1_500, "number": 1}


def build_chart(
    engine: Engine,
    *,
    sql: str,
    type: str,
    title: str,
    x: str | None = None,
    y: str,
    series: str | None = None,
    unit: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    if type not in CHART_TYPES:
        raise DataError(f"Chart type must be one of: {', '.join(CHART_TYPES)}.")
    if unit and len(unit) > 12:
        raise DataError("Keep the unit short, such as $, %, kg or orders.")
    if type == "number":
        x = series = None
    elif not x:
        raise DataError(f"A {type} chart needs an x column.")

    limit = MAX_POINTS[type] * (MAX_SERIES if type in {"bar", "line"} else 1)
    result = engine.query(sql, max_rows=limit)
    if not result.rows:
        raise DataError("The query returned no rows, so there is nothing to draw.")
    if type == "number" and (result.truncated or len(result.rows) > 1):
        raise DataError("A number chart needs a query that returns exactly one row.")
    if result.truncated:
        raise DataError(f"Too many points for a {type} chart. Aggregate the data or keep the top rows.")

    if len(set(result.columns)) != len(result.columns):
        raise DataError("Two columns have the same name. Give each column its own alias.")
    for role, name in (("x", x), ("y", y), ("series", series)):
        if name and name not in result.columns:
            raise DataError(
                f"There is no column called {name} for {role}. "
                f"The query returned: {', '.join(result.columns)}."
            )
    index = {name: i for i, name in enumerate(result.columns)}
    if kind_of(result.types[index[y]]) != "number":
        raise DataError(f"The y column {y} must hold numbers.")
    x_kind = kind_of(result.types[index[x]]) if x else None
    if type == "scatter" and x_kind != "number":
        raise DataError(f"A scatter chart needs numbers on x, and {x} does not hold numbers.")

    if series:
        names = {row[index[series]] for row in result.rows}
        most = MAX_SCATTER_SERIES if type == "scatter" else MAX_SERIES
        if len(names) > most:
            raise DataError(
                f"{len(names)} series is too many to read. Keep the largest "
                f"{most - 1} and group the rest as 'Other'."
            )
    if x and type in {"bar", "line"}:
        keys = [(row[index[x]], row[index[series]] if series else None) for row in result.rows]
        if len(set(map(str, keys))) != len(keys):
            raise DataError(
                "Some x values appear more than once. Aggregate to one row for each x"
                + (" and series." if series else ", or set a series column.")
            )
        if len({str(k[0]) for k in keys}) > MAX_POINTS[type]:
            raise DataError(f"Too many x values for a {type} chart. Keep the top rows.")

    return {
        "id": uuid.uuid4().hex[:10],
        "type": type,
        "title": title.strip() or "Untitled chart",
        "x": x,
        "x_kind": x_kind,
        "y": y,
        "series": series,
        "unit": unit or "",
        "note": note,
        "sql": sql.strip(),
        "columns": result.columns,
        "types": result.types,
        "rows": result.rows,
    }
