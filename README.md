# ReconcileQL

**Two queries, two numbers. ReconcileQL tells you why.**

Finance says March revenue was $670,365.82. The sales dashboard says $668,435.41. They are only $1,930 apart, so it
looks like rounding. It is not. One query counts some orders twice, the other drops the last evening of the month and
every order with a NULL status. The errors almost cancel out.

ReconcileQL runs both queries on the same data and splits the gap into named causes. For each cause it shows the
dollars it explains and the real rows behind it.

```bash
pip install git+https://github.com/manishreddy998/reconcileql
reconcileql demo
reconcileql diff examples/finance_revenue.sql examples/dashboard_revenue.sql --db demo.duckdb --money
```

```
ReconcileQL

  A  examples/finance_revenue.sql             $670,365.82
  B  examples/dashboard_revenue.sql           $668,435.41
     gap (B minus A)                           -$1,930.41

Causes, largest first (share of all movement)
  1  join fan-out                     +$56,542.33    49.2%  143 order_id value(s)
  2  time zone or date boundary       -$38,579.09    33.5%  103 order_id value(s)
  3  NULL handling                    -$19,893.65    17.3%  60 order_id value(s)
     explained                         -$1,930.41   100.0%

  The causes pull in opposite directions. The gap of -$1,930.41 hides $115,015.07 of movement.

join fan-out, top 3 of 143
  order_id 846  +$1,338.48  key reaches the aggregate 2 times on side B but has 1 source row(s). payments has up to 2 rows per join key in INNER JOIN payments AS p ON p.order_id = o.order_id
  ...

time zone or date boundary, top 3 of 103
  order_id 5113  -$1,176.60  `o.created_at BETWEEN '2026-03-01' AND '2026-03-31'` is false on side B
      o.status=paid, o.created_at=2026-03-31 19:28:00
  ...

NULL handling, top 3 of 60
  order_id 2356  -$920.81  `o.status <> 'cancelled'` is NULL on side B, so the row is dropped
      o.status=NULL, o.created_at=2026-03-26 18:52:34
  ...

Key order_id, 1,881 values compared, 15 queries, 0.08 s
```

The full output is in [docs/demo-output.txt](docs/demo-output.txt). The tool reports 0.08 s for the analysis. The
whole command, with Python start up, took 0.24 to 0.29 s over five runs on an 8 core Linux box with DuckDB 1.5.6.

The two queries are in [examples/](examples). The dashboard query joins `payments` (some orders are paid in two
parts), uses `BETWEEN '2026-03-01' AND '2026-03-31'` on a timestamp (so it stops at midnight on the 31st), and
filters with `status <> 'cancelled'` (which is NULL, not true, when status is NULL).

## What it finds

| Cause | What it means | Example |
|---|---|---|
| join fan-out | A join matches more than one row per key, so the key is counted more than once | joining `payments` when some orders have two payments |
| inner join drops rows | An inner join finds no match, so the key is lost | orders whose customer is missing from `customers` |
| filter difference | One side has a filter the other does not | `channel <> 'store'` |
| NULL handling | A filter or expression is NULL for some rows, and they disappear | `status <> 'cancelled'`, `SUM(amount - discount)` |
| time zone or date boundary | A date or timestamp filter cuts at a different point | UTC against Toronto time, `BETWEEN` on a timestamp |
| duplicate rows | The source has exact copy rows and only one side removes them | a load that ran twice |
| grain mismatch | A per order value is added once per order line, or a table's grain changed | `SUM(shipping_fee)` from `order_items` |
| different metric expression | Same rows, different value per row | gross against net amount |
| rows missing from one source | The key is not in the other side's source at all | comparing two databases |

## How it works

The full design, with a diagram, is in [docs/architecture.md](docs/architecture.md). In short

1. Both queries are parsed with sqlglot. ReconcileQL finds the aggregate, the source table, the joins and each top
   level filter.
2. It picks a key, the thing being counted, such as `order_id`. You can pass `--key`, or it picks a shared column
   that is close to unique.
3. It rewrites each query to return a total per key, and merges the two sides in Python. The per key differences
   add up to the full gap.
4. For every key that moved, it finds the reason on the data.
   - The key is missing on one side. That side is run again without its WHERE clause, each filter becomes a true or
     false column, and inner joins become left joins with a match flag. The filter or join that removed the key is
     the cause.
   - The key reached the aggregate more times on one side. Rows per key are counted in the source alone. More rows
     after the joins means fan-out. Exact copies in the source means duplicates. Different rows in the source means a
     grain mismatch.
   - Same rows, different total. NULL contributions on one side means NULL handling. Otherwise the expressions differ.
5. Causes are grouped and sorted by size, with real rows as evidence.

There is no language model in the loop. Every line in the report comes from a query result, and the same input gives
the same report every time.

## Compare a query with a certified dbt metric

```bash
dbt parse
reconcileql diff my_query.sql metric:revenue --manifest target/manifest.json --db warehouse.duckdb
```

Simple dbt metrics are turned into SQL from `manifest.json`. Measures with `sum`, `count`, `count_distinct` and
`sum_boolean` work. Metric filters written with `Dimension`, `TimeDimension` and `Entity` are rendered. The primary
entity of the semantic model becomes the key.

## Check key metrics in a pull request

`reconcileql guard` runs a list of key metrics on a database built from the base branch and one built from the pull
request. When a metric moves more than its threshold, the check fails and the explanation goes into the job summary.

```yaml
# reconcileql.yml
manifest: target/manifest.json
metrics:
  - name: revenue
    dbt_metric: revenue
    threshold_pct: 0.5
    money: true
  - name: orders
    sql: SELECT COUNT(DISTINCT order_id) FROM main.fct_orders
    threshold_pct: 0
```

```yaml
# .github/workflows/metrics.yml, after building base.duckdb and head.duckdb with dbt
- uses: manishreddy998/reconcileql@main
  with:
    config: reconcileql.yml
    base: base.duckdb
    head: head.duckdb
```

This repo's own CI does exactly that on [examples/shop_dbt](examples/shop_dbt). The pull request change in
`pr_change/fct_orders.sql` adds a left join to `payments`. The order count stays at 5,391, so a row count test
would pass. Revenue moves from $1,891,920.88 to $2,058,396.14 (+8.80%), and the check fails with this reason.

```
fct_orders has 2 different rows for this key on head and 1 on base. The table's grain changed, often from a new join
```

## Benchmark

Seeded disagreements on the demo database (seed 7, 6,000 orders). Each case is two queries and the causes an analyst
would name. Labels were written before each set was run. A cause counts as found when ReconcileQL reports it with a
non zero amount. A false positive is a reported cause that is not in the label.

| Set | Cases | Causes to find | Found | Exact cause set | False positives | Controls clean | Median time |
|---|---:|---:|---:|---:|---:|---:|---:|
| Development | 56 | 57 | 57 (100%) | 56 of 56 | 0 | 8 of 8 | 0.034 s |
| Held-out, first and only run | 20 | 21 | 19 (90.5%) | 18 of 20 | 1 | 2 of 2 | 0.043 s |

Per cause, both sets together

| Cause | Cases | Found | Catch rate | False positives |
|---|---:|---:|---:|---:|
| join fan-out | 13 | 13 | 100% | 0 |
| inner join drops rows | 8 | 8 | 100% | 0 |
| filter difference | 14 | 12 | 85.7% | 0 |
| NULL handling | 12 | 12 | 100% | 0 |
| time zone or date boundary | 12 | 12 | 100% | 0 |
| duplicate rows | 9 | 9 | 100% | 0 |
| grain mismatch | 8 | 8 | 100% | 0 |
| different metric expression | 2 | 2 | 100% | 0 |
| rows missing from one source | 0 | 0 | | 1 |

How to read this honestly

- I wrote the development set while building the tool, so 100% there mostly shows that the cases I had in mind work.
- The held-out set was written after that, on purpose with SQL shapes the development set does not use, and run
  once with no code changes. Its numbers are the more honest ones.
- Both misses are filter cases. In `h-filter-inside-cte` the filter sits inside a CTE. The probes only see top level
  filters, so the gap is reported as "rows missing from one source" instead of a filter. That is a real limit and
  also the one false positive. In `h-filter-case-metric` my label was wrong. `SUM(CASE WHEN channel = 'store' THEN 0
  ELSE amount END)` and a `channel <> 'store'` filter return the same number, so there was nothing to find. I left
  the label as it was written.
- All cases run on one synthetic shop dataset. Real warehouses are messier. Reports from real data are very welcome.

```bash
python bench/run.py                 # development set
python bench/run.py --set holdout   # held-out set
```

Every case and result is in [bench/](bench), including `RESULTS_dev.md` and `RESULTS_holdout.md`.

## BigQuery

```bash
pip install "reconcileql[bigquery] @ git+https://github.com/manishreddy998/reconcileql"
reconcileql diff a.sql b.sql --engine bigquery --project my-project --key order_id
```

Every BigQuery job sets `maximum_bytes_billed` (10 GiB by default, change it with `--max-bytes`). Probes for missing
keys run only for the keys that need a reason, 500 at a time.

To be clear about testing, BigQuery support is tested with a fake client, not against live BigQuery. The fake client
checks that every generated query parses as BigQuery SQL, translates it to DuckDB with sqlglot and runs it on the test
data. That proves the logic and the SQL shape, but not BigQuery specific behaviour such as costs, quotas or type edge
cases. DuckDB is tested for real.

## Python API

```python
from reconcileql import explain
from reconcileql.engines import DuckDBEngine

report = explain(open("a.sql").read(), open("b.sql").read(), DuckDBEngine("warehouse.duckdb"))
report.gap               # B minus A
report.causes            # name, amount, number of keys, evidence rows
report.unexplained       # what is left, 0 when the causes add up
report.to_dict()         # for logs and dashboards
```

## Limits

- The queries must return one number from `SUM` or `COUNT` (`COUNT(*)`, `COUNT(col)`, `COUNT(DISTINCT key)`).
  `AVG`, `MIN`, `MAX`, `GROUP BY` and `HAVING` in the outer query are not supported yet and give a clear error.
- Only top level filters in the outer query are checked one by one. A filter inside a CTE or subquery shows up as
  rows missing from one source.
- When a key is removed by more than one filter, its amount is split evenly between the causes.
- Per key totals are pulled into memory. That is fine for millions of keys, not for billions.
- Time filters are spotted from date literals, date functions, `AT TIME ZONE` and column names like `created_at`. A
  time column with an odd name and no date literal is reported as a plain filter.

## Layout

```
src/reconcileql/parse.py     reads a metric query into aggregate, source, joins and filters
src/reconcileql/rewrite.py   builds the probe queries with sqlglot
src/reconcileql/explain.py   splits the gap by key and names the causes
src/reconcileql/engines.py   DuckDB and BigQuery
src/reconcileql/dbt.py       simple dbt metrics from manifest.json
src/reconcileql/guard.py     the pull request check
src/reconcileql/report.py    text, markdown and JSON output
bench/                       benchmark cases, runner and results
examples/                    the demo queries and an example dbt project
action.yml                   GitHub Action
```

## Development

```bash
python -m pip install -e '.[dev]'
python -m pytest
```

56 tests, including one test per cause on small DuckDB tables, the BigQuery fake client tests, the dbt and guard
tests and a floor on the development benchmark.

## License

MIT. Copyright 2026 Manish Reddy.

---

Built by Manish Reddy, Data/AI Engineer in Toronto. [LinkedIn](https://www.linkedin.com/in/manish-re-50c02a719k/) · [GitHub](https://github.com/manishreddy998)
