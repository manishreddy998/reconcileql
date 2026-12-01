import json
from pathlib import Path

import pytest

from reconcileql.cli import main
from reconcileql.demo import build

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory):
    return build(tmp_path_factory.mktemp("demo") / "demo.duckdb", seed=7, orders=1500)


def test_demo_is_deterministic(tmp_path):
    import duckdb

    a = build(tmp_path / "a.duckdb", seed=3, orders=300)
    b = build(tmp_path / "b.duckdb", seed=3, orders=300)
    q = "SELECT COUNT(*), SUM(amount), (SELECT COUNT(*) FROM orders_raw), (SELECT COUNT(*) FROM payments) FROM orders"
    assert duckdb.connect(str(a)).execute(q).fetchall() == duckdb.connect(str(b)).execute(q).fetchall()


def test_diff_text(demo_db, capsys):
    code = main(
        [
            "diff",
            str(ROOT / "examples/finance_revenue.sql"),
            str(ROOT / "examples/dashboard_revenue.sql"),
            "--db",
            str(demo_db),
            "--money",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "join fan-out" in out
    assert "time zone or date boundary" in out
    assert "NULL handling" in out
    assert "100.0%" in out
    assert "o.status=NULL" in out
    assert "None" not in out


def test_diff_json_and_fail_on_gap(demo_db, capsys):
    code = main(
        [
            "diff",
            str(ROOT / "examples/finance_revenue.sql"),
            str(ROOT / "examples/dashboard_revenue.sql"),
            "--db",
            str(demo_db),
            "--format",
            "json",
            "--fail-on-gap",
        ]
    )
    data = json.loads(capsys.readouterr().out)
    assert code == 1
    assert {c["cause"] for c in data["causes"]} == {"join_fanout", "time_window", "null_handling"}
    assert data["explained"] == pytest.approx(data["gap"], abs=0.01)


def test_diff_markdown_inline_sql(demo_db, capsys):
    code = main(
        [
            "diff",
            "SELECT SUM(amount) FROM orders",
            "SELECT SUM(amount) FROM orders WHERE channel <> 'store'",
            "--db",
            str(demo_db),
            "--format",
            "markdown",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "| filter difference |" in out


def test_unsupported_query_exits_2(demo_db, capsys):
    code = main(["diff", "SELECT AVG(amount) FROM orders", "SELECT SUM(amount) FROM orders", "--db", str(demo_db)])
    assert code == 2
    assert "AVG is not supported" in capsys.readouterr().err
