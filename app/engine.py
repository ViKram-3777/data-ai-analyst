"""The data layer: loads files into DuckDB, runs read-only SQL, profiles tables.

Both the model and the user write SQL against this, and uploaded data can come
from anywhere, so the limits are enforced by DuckDB itself and not by a prompt.
"""

from __future__ import annotations

import datetime as dt
import decimal
import math
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

QUERY_TIMEOUT_SECONDS = 20
MAX_ROWS = 5_000
MEMORY_LIMIT = "1GB"
SUPPORTED = {".csv", ".tsv", ".txt", ".xlsx", ".parquet", ".json", ".jsonl", ".ndjson"}

NUMERIC = re.compile(r"^(U?(TINY|SMALL|BIG|HUGE)INT|U?INTEGER|FLOAT|DOUBLE|DECIMAL)")
TEMPORAL = re.compile(r"^(DATE|TIMESTAMP)")


class DataError(Exception):
    """A problem to show to the user or return to the model, in plain words."""


@dataclass
class Result:
    columns: list[str]
    types: list[str]
    rows: list[list[Any]]
    truncated: bool = False
    ms: int = 0

    def as_dict(self) -> dict:
        return {
            "columns": self.columns,
            "types": self.types,
            "rows": self.rows,
            "truncated": self.truncated,
            "ms": self.ms,
        }


@dataclass
class Table:
    name: str
    source: str
    rows: int
    columns: list[dict] = field(default_factory=list)
    sample: bool = False

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "source": self.source,
            "rows": self.rows,
            "columns": self.columns,
            "sample": self.sample,
        }


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def clean(value: Any) -> Any:
    """Make a database value safe for JSON."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        # JavaScript loses precision past 2^53, so very large ids travel as text.
        return value if abs(value) < 2**53 else str(value)
    if isinstance(value, decimal.Decimal):
        value = float(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dt.datetime):
        if value.time() == dt.time() and value.tzinfo is None:
            return value.date().isoformat()
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    return str(value)


def kind_of(sql_type: str) -> str:
    if NUMERIC.match(sql_type):
        return "number"
    if TEMPORAL.match(sql_type):
        return "date"
    if sql_type == "BOOLEAN":
        return "boolean"
    return "text"


class Engine:
    def __init__(self, timeout: float = QUERY_TIMEOUT_SECONDS) -> None:
        self.timeout = timeout
        self.tables: dict[str, Table] = {}
        self.version = 0  # goes up whenever the set of tables changes
        self._lock = threading.RLock()
        self._inbox = Path(tempfile.mkdtemp(prefix="analyst-"))
        self._con = duckdb.connect(":memory:")
        for statement in (
            f"SET memory_limit='{MEMORY_LIMIT}'",
            f"SET allowed_directories=[{literal(self._inbox.as_posix())}]",
            "SET enable_external_access=false",
            "SET python_enable_replacements=false",
            "SET lock_configuration=true",  # must be last: nothing can undo the above
        ):
            self._con.execute(statement)

    def close(self) -> None:
        with self._lock:
            self._con.close()
        shutil.rmtree(self._inbox, ignore_errors=True)

    # Queries -----------------------------------------------------------------

    def query(self, sql: str, max_rows: int = MAX_ROWS) -> Result:
        """Run one SELECT. Anything else is refused before it reaches the data."""
        with self._lock:
            try:
                statements = self._con.extract_statements(sql)
            except duckdb.Error as error:
                raise DataError(str(error)) from error
            if len(statements) != 1:
                raise DataError("Send exactly one SQL statement.")
            if statements[0].type != duckdb.StatementType.SELECT:
                raise DataError("Only SELECT queries are allowed. The data is read-only.")
            return self._run(statements[0], max_rows)

    def _run(self, statement: Any, max_rows: int) -> Result:
        timed_out = threading.Event()

        def stop() -> None:
            timed_out.set()
            self._con.interrupt()

        timer = threading.Timer(self.timeout, stop)
        started = time.perf_counter()
        timer.start()
        try:
            cursor = self._con.execute(statement)
            columns = [c[0] for c in cursor.description]
            types = [str(c[1]) for c in cursor.description]
            rows = cursor.fetchmany(max_rows + 1)
        except duckdb.Error as error:
            if timed_out.is_set():
                raise DataError(
                    f"The query was stopped after {self.timeout:g} seconds. "
                    "Filter or aggregate the data first."
                ) from error
            raise DataError(str(error)) from error
        finally:
            timer.cancel()
        return Result(
            columns=columns,
            types=types,
            rows=[[clean(v) for v in row] for row in rows[:max_rows]],
            truncated=len(rows) > max_rows,
            ms=round((time.perf_counter() - started) * 1000),
        )

    # Tables ------------------------------------------------------------------

    def _free_name(self, wanted: str) -> str:
        name = re.sub(r"[\W_]+", "_", wanted.lower(), flags=re.ASCII).strip("_") or "data"
        if name[0].isdigit():
            name = "t_" + name
        name = name[:50]
        candidate, n = name, 2
        while candidate in self.tables:
            candidate, n = f"{name}_{n}", n + 1
        return candidate

    def _register(self, name: str, source: str, sample: bool = False) -> Table:
        rows = self._con.execute(f"SELECT count(*) FROM {quote(name)}").fetchone()[0]
        described = self._con.execute(f"DESCRIBE {quote(name)}").fetchall()
        columns = [{"name": c[0], "type": c[1], "kind": kind_of(c[1])} for c in described]
        table = Table(name, source, rows, columns, sample)
        self.tables[name] = table
        self.version += 1
        return table

    def add_rows(self, name: str, schema: str, rows: list[tuple], source: str) -> Table:
        """Create a table from Python rows. Used for the sample data."""
        with self._lock:
            name = self._free_name(name)
            self._con.execute(f"CREATE TABLE {quote(name)} ({schema})")
            width = len(rows[0])
            marks = "(" + ",".join("?" * width) + ")"
            for start in range(0, len(rows), 500):
                chunk = rows[start : start + 500]
                self._con.execute(
                    f"INSERT INTO {quote(name)} VALUES {','.join([marks] * len(chunk))}",
                    [value for row in chunk for value in row],
                )
            return self._register(name, source, sample=True)

    def load_file(self, filename: str, content: bytes) -> list[Table]:
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED:
            raise DataError(
                f"{suffix or 'This file type'} is not supported. "
                "Use CSV, TSV, Excel (.xlsx), Parquet or JSON."
            )
        if not content.strip():
            raise DataError(f"{filename} is empty.")
        stem = Path(filename).stem
        with self._lock:
            if suffix == ".xlsx":
                return self._load_excel(filename, stem, content)
            return [self._load_direct(filename, stem, suffix, content)]

    def _load_direct(self, filename: str, stem: str, suffix: str, content: bytes) -> Table:
        # The name on disk is ours, so nothing in the uploaded name reaches a path.
        path = self._inbox / f"upload{suffix}"
        reader = {".parquet": "read_parquet", ".json": "read_json"}.get(suffix, "read_csv")
        if suffix in {".jsonl", ".ndjson"}:
            reader = "read_json"
        options = ", sample_size=-1" if reader == "read_csv" else ""
        name = self._free_name(stem)
        try:
            path.write_bytes(content)
            self._con.execute(
                f"CREATE TABLE {quote(name)} AS "
                f"SELECT * FROM {reader}({literal(path.as_posix())}{options})"
            )
        except duckdb.Error as error:
            reason = str(error).splitlines()[0].replace(path.as_posix(), filename)
            raise DataError(f"Could not read {filename}. {reason}") from error
        finally:
            path.unlink(missing_ok=True)
        return self._register(name, filename)

    def _load_excel(self, filename: str, stem: str, content: bytes) -> list[Table]:
        import io

        import pandas as pd

        try:
            sheets = pd.read_excel(io.BytesIO(content), sheet_name=None)
        except Exception as error:  # openpyxl raises many unrelated types
            raise DataError(f"Could not read {filename} as an Excel workbook.") from error
        sheets = {k: v for k, v in sheets.items() if len(v.columns) and len(v)}
        if not sheets:
            raise DataError(f"{filename} has no sheets with data.")
        tables = []
        for sheet, frame in sheets.items():
            # Going through CSV lets DuckDB infer types the same way as for any other file.
            text = frame.to_csv(index=False).encode("utf-8")
            label = f"{filename} / {sheet}" if len(sheets) > 1 else filename
            wanted = f"{stem}_{sheet}" if len(sheets) > 1 else stem
            tables.append(self._load_direct(label, wanted, ".csv", text))
        return tables

    def drop(self, name: str) -> None:
        with self._lock:
            if name not in self.tables:
                raise DataError(f"There is no table called {name}.")
            self._con.execute(f"DROP TABLE {quote(name)}")
            del self.tables[name]
            self.version += 1

    def schema_text(self) -> str:
        """The table list as the model sees it."""
        if not self.tables:
            return "There are no tables loaded."
        lines = []
        for table in self.tables.values():
            columns = ", ".join(f"{quote(c['name'])} {c['type']}" for c in table.columns)
            lines.append(f"{quote(table.name)} ({table.rows:,} rows): {columns}")
        return "\n".join(lines)

    # Profiling ---------------------------------------------------------------

    def profile(self, name: str) -> dict:
        with self._lock:
            table = self.tables.get(name)
            if table is None:
                known = ", ".join(self.tables) or "none"
                raise DataError(f"There is no table called {name}. Tables: {known}.")
            source = quote(name)
            distinct_rows = self.query(
                f"SELECT count(*) FROM (SELECT DISTINCT * FROM {source})"
            ).rows[0][0]
            return {
                "table": name,
                "rows": table.rows,
                "duplicate_rows": table.rows - distinct_rows,
                "columns": [self._profile_column(source, c, table.rows) for c in table.columns],
            }

    def _profile_column(self, source: str, column: dict, rows: int) -> dict:
        c = quote(column["name"])
        missing, distinct = self.query(
            f"SELECT count(*) - count({c}), count(DISTINCT {c}) FROM {source}"
        ).rows[0]
        out = {
            "name": column["name"],
            "type": column["type"],
            "missing": missing,
            "missing_pct": round(100 * missing / rows, 1) if rows else 0,
            "distinct": distinct,
        }
        if column["kind"] == "number":
            stats = self.query(
                f"SELECT min({c}), quantile_cont({c}::DOUBLE, 0.25), median({c}), avg({c}), "
                f"quantile_cont({c}::DOUBLE, 0.75), max({c}) FROM {source}"
            ).rows[0]
            keys = ("min", "q1", "median", "mean", "q3", "max")
            out.update({k: round(v, 4) if isinstance(v, float) else v for k, v in zip(keys, stats)})
            if isinstance(out["q1"], (int, float)) and isinstance(out["q3"], (int, float)):
                spread = 1.5 * (out["q3"] - out["q1"])
                out["outliers"] = self.query(
                    f"SELECT count(*) FROM {source} "
                    f"WHERE {c} < {out['q1'] - spread} OR {c} > {out['q3'] + spread}"
                ).rows[0][0]
        elif column["kind"] == "date":
            out["min"], out["max"] = self.query(f"SELECT min({c}), max({c}) FROM {source}").rows[0]
        if column["kind"] in {"text", "boolean"} or distinct <= 12:
            out["top"] = [
                {"value": value, "count": count}
                for value, count in self.query(
                    f"SELECT {c}, count(*) AS n FROM {source} WHERE {c} IS NOT NULL "
                    "GROUP BY 1 ORDER BY n DESC, 1 LIMIT 5"
                ).rows
            ]
        return out
