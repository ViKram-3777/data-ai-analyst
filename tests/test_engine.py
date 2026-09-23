import io
import time

import pandas as pd
import pytest

from app.charts import build_chart
from app.engine import DataError, Engine


@pytest.fixture
def engine():
    made = Engine()
    made.load_file("sales.csv", b"day,shop,amount\n2025-01-01,A,10\n2025-01-02,A,\n2025-01-03,B,30\n2025-01-03,B,30\n")
    yield made
    made.close()


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE sales",
        "INSERT INTO sales VALUES ('2025-01-01', 'C', 1)",
        "UPDATE sales SET amount = 0",
        "COPY sales TO 'out.csv'",
        "SET enable_external_access = true",
        "ATTACH 'other.db'",
        "INSTALL httpfs",
        "SELECT 1; DROP TABLE sales",
        "WITH x AS (SELECT 1) INSERT INTO sales SELECT '2025-01-01', 'C', 1",
        "",
    ],
)
def test_only_one_select_is_allowed(engine, sql):
    with pytest.raises(DataError):
        engine.query(sql)
    assert engine.query("SELECT count(*) FROM sales").rows == [[4]]


def test_queries_cannot_read_files_or_python_variables(engine, tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")
    path = secret.as_posix()
    hidden = pd.DataFrame({"a": [1]})  # noqa: F841 - must not be reachable by name
    for sql in (
        f"SELECT * FROM read_csv('{path}')",
        f"SELECT * FROM read_text('{path}')",
        f"SELECT * FROM '{path}'",
        f"SELECT * FROM glob('{tmp_path.as_posix()}/*')",
        "SELECT * FROM read_csv('https://example.com/a.csv')",
        "SELECT * FROM hidden",
    ):
        with pytest.raises(DataError):
            engine.query(sql)


def test_slow_query_is_stopped_and_the_engine_recovers():
    engine = Engine(timeout=0.5)
    started = time.perf_counter()
    with pytest.raises(DataError, match="stopped after 0.5 seconds"):
        engine.query("SELECT sum(sqrt(a.range * b.range)) FROM range(1000000) a, range(1000000) b")
    assert time.perf_counter() - started < 10
    assert engine.query("SELECT 1").rows == [[1]]
    engine.close()


def test_rows_are_capped(engine):
    result = engine.query("SELECT * FROM range(100)", max_rows=10)
    assert len(result.rows) == 10 and result.truncated


def test_values_are_safe_for_json(engine):
    row = engine.query(
        "SELECT 9007199254740993, 'nan'::DOUBLE, DATE '2025-01-02', 1.50::DECIMAL(5,2), NULL, [1, 2]"
    ).rows[0]
    assert row == ["9007199254740993", None, "2025-01-02", 1.5, None, [1, 2]]


def test_file_types_and_names(engine):
    frame = pd.DataFrame({"n": [1, 2], "when": ["2025-01-01", "2025-02-01"]})
    workbook = io.BytesIO()
    with pd.ExcelWriter(workbook) as writer:
        frame.to_excel(writer, sheet_name="First one", index=False)
        frame.to_excel(writer, sheet_name="Second", index=False)
        pd.DataFrame().to_excel(writer, sheet_name="Blank")
    sheets = engine.load_file("2025 Plan!.xlsx", workbook.getvalue())
    assert [t.name for t in sheets] == ["t_2025_plan_first_one", "t_2025_plan_second"]
    assert [c["kind"] for c in sheets[0].columns] == ["number", "date"]
    assert engine.load_file("a.json", b'[{"x": 1}, {"x": 2}]')[0].rows == 2
    assert engine.load_file("a.jsonl", b'{"x": 1}\n{"x": 2}\n')[0].name == "a_2"
    assert engine.load_file("a.tsv", b"p\tq\n1\t2\n")[0].columns[1]["name"] == "q"
    assert engine.load_file("sales.csv", b"v\n1\n")[0].name == "sales_2"
    assert engine.load_file("../../x'); DROP TABLE sales;--.csv", b"v\n1\n")[0].rows == 1
    assert engine.query("SELECT count(*) FROM sales").rows == [[4]]
    assert list(engine._inbox.iterdir()) == []


def test_parquet(engine, tmp_path):
    import duckdb

    path = tmp_path / "p.parquet"
    duckdb.sql("SELECT 1 AS a, 'x' AS b").write_parquet(str(path))
    assert engine.load_file("p.parquet", path.read_bytes())[0].rows == 1


@pytest.mark.parametrize(
    "name, content", [("a.pdf", b"x"), ("a.csv", b""), ("a.xlsx", b"nope"), ("a.parquet", b"nope"), ("a.json", b"{[")]
)
def test_bad_files_are_refused(engine, name, content):
    with pytest.raises(DataError):
        engine.load_file(name, content)
    assert list(engine.tables) == ["sales"]
    assert list(engine._inbox.iterdir()) == []


def test_profile(engine):
    profile = engine.profile("sales")
    day, shop, amount = profile["columns"]
    assert profile["rows"] == 4 and profile["duplicate_rows"] == 1
    assert (day["min"], day["max"]) == ("2025-01-01", "2025-01-03")
    assert shop["top"][0] == {"value": "A", "count": 2}
    assert amount["missing"] == 1 and amount["missing_pct"] == 25 and amount["median"] == 30


def test_profile_counts_outliers(engine):
    rows = "\n".join(["v"] + ["10", "11", "12", "13"] * 5 + ["500"])
    engine.load_file("out.csv", rows.encode())
    assert engine.profile("out")["columns"][0]["outliers"] == 1


def test_profile_of_awkward_columns(engine):
    engine.load_file("odd.csv", b'"a ""b""",empty,flag\n1,,true\n2,,false\n')
    columns = engine.profile("odd")["columns"]
    assert columns[0]["name"] == 'a "b"' and columns[1]["missing"] == 2


def test_charts_are_checked(engine):
    daily = "SELECT day, shop, sum(amount) AS total FROM sales GROUP BY ALL ORDER BY day"
    chart = build_chart(engine, sql=daily, type="line", title="T", x="day", y="total", series="shop")
    assert chart["x_kind"] == "date" and len(chart["rows"]) == 3
    bad = [
        dict(sql=daily, type="pie", x="day", y="total"),
        dict(sql=daily, type="bar", x="nope", y="total"),
        dict(sql=daily, type="bar", x="day", y="shop"),
        dict(sql=daily, type="scatter", x="shop", y="total"),
        dict(sql=daily, type="number", y="total"),
        dict(sql="SELECT * FROM sales WHERE false", type="bar", x="day", y="amount"),
        dict(sql="SELECT * FROM sales", type="bar", x="shop", y="amount"),
        dict(sql="SELECT range AS s, 1 AS x, 1 AS y FROM range(7)", type="line", x="x", y="y", series="s"),
        dict(sql="SELECT range AS s, 1 AS x, 1 AS y FROM range(4)", type="scatter", x="x", y="y", series="s"),
        dict(sql="SELECT range AS x, 1 AS y FROM range(500)", type="bar", x="x", y="y"),
    ]
    for spec in bad:
        with pytest.raises(DataError):
            build_chart(engine, title="T", **spec)
