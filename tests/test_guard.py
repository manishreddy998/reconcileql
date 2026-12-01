from pathlib import Path

import duckdb
import pytest

from reconcileql.cli import main
from reconcileql.engines import DuckDBEngine
from reconcileql.guard import guard_markdown, load_config, run_guard

FIXTURES = Path(__file__).parent / "fixtures"


def make_db(path, with_join):
    con = duckdb.connect(str(path))
    con.execute(
        "CREATE TABLE fct_orders AS SELECT * FROM (VALUES (1, 100.0, TIMESTAMP '2026-03-01 01:00:00'), "
        "(2, 50.0, TIMESTAMP '2026-03-02 01:00:00'), (3, 25.0, TIMESTAMP '2026-04-03 01:00:00')) t(order_id, amount, created_at)"
    )
    if with_join:
        con.execute("INSERT INTO fct_orders VALUES (2, 50.0, TIMESTAMP '2026-03-02 01:00:00')")
        con.execute("ALTER TABLE fct_orders ADD COLUMN payment_id INT")
        con.execute("UPDATE fct_orders SET payment_id = rowid")
    con.close()
    return path


@pytest.fixture
def config(tmp_path):
    cfg = tmp_path / "reconcileql.yml"
    (tmp_path / "manifest.json").write_text((FIXTURES / "manifest.json").read_text())
    cfg.write_text(
        "manifest: manifest.json\n"
        "metrics:\n"
        "  - name: revenue\n    dbt_metric: revenue\n    threshold_pct: 1\n    money: true\n"
        "  - name: orders\n    sql: SELECT COUNT(DISTINCT order_id) FROM main.fct_orders\n"
    )
    return cfg


def test_guard_fails_and_explains(tmp_path, config):
    base = make_db(tmp_path / "base.duckdb", with_join=False)
    head = make_db(tmp_path / "head.duckdb", with_join=True)
    checks = load_config(config)
    result = run_guard(checks, DuckDBEngine(str(base), read_only=True), DuckDBEngine(str(head), read_only=True))
    assert not result.passed
    revenue, orders = result.results
    assert revenue.change_pct == pytest.approx(100 * 50 / 175)
    assert [c.name for c in revenue.report.causes] == ["grain"]
    assert orders.passed
    md = guard_markdown(result)
    assert "| revenue | $175.00 | $225.00 |" in md
    assert "grain changed" in md


def test_guard_cli_passes_when_nothing_moves(tmp_path, config, capsys):
    base = make_db(tmp_path / "base.duckdb", with_join=False)
    summary = tmp_path / "summary.md"
    code = main(["guard", "--config", str(config), "--base", str(base), "--head", str(base), "--summary", str(summary)])
    assert code == 0
    assert "ok" in capsys.readouterr().out
    assert "ReconcileQL metric check" in summary.read_text()


def test_guard_cli_exit_code(tmp_path, config):
    base = make_db(tmp_path / "base.duckdb", with_join=False)
    head = make_db(tmp_path / "head.duckdb", with_join=True)
    assert main(["guard", "--config", str(config), "--base", str(base), "--head", str(head)]) == 1
