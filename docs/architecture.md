# ReconcileQL architecture

## The problem

Two queries both say they compute revenue. One says $1.28M and the other says $1.39M. Someone has to find out why.
Most of the time the reason is one of a short list of mistakes. A join that repeats rows. A filter that one query has
and the other does not. A table at the wrong grain. A `<>` that quietly drops NULL rows. A date range that ends at
midnight in the wrong time zone. Rows that were loaded twice.

Finding which one it is usually means copying both queries, cutting them apart, and running pieces by hand until the
numbers line up. ReconcileQL does that cutting apart for you, on the real data, and shows the rows that cause the gap.

## Goals

1. Name the cause of a gap between two numbers, using the cause names an analyst would use.
2. Show the rows behind each cause, and how many dollars (or units) of the gap each cause explains.
3. Explain the full gap, or say clearly how much is left unexplained.
4. Run the same way on DuckDB (local, free) and BigQuery (where the real data lives).
5. Work as a CI check, so a dbt model change that moves a key metric fails the pull request with a reason.

## Non goals

1. It does not fix the query. It tells you which query does what, and you decide which one is right.
2. It does not guess with a language model. Every statement in the report comes from a query result.
3. It does not handle every SQL shape. It targets the metric queries people actually argue about, one number from a
   `SUM` or `COUNT` over a table, with joins and filters.

## Components

```mermaid
flowchart LR
    A[query A sql] --> P[parse]
    B[query B sql or dbt metric] --> D[dbt metric resolver]
    D --> P
    P --> R[rewriter]
    R --> E1[engine for side A]
    R --> E2[engine for side B]
    E1 --> X[explainer]
    E2 --> X
    X --> O[report as text, markdown or json]
    G[guard for CI] --> X
    G --> O
```

| Module | Job |
|---|---|
| `parse.py` | Reads a metric query with sqlglot. Finds the aggregate, the source table, the joins and each top level filter. |
| `rewrite.py` | Builds the probe queries for one side. Per key totals, filter checks without the WHERE clause, row counts on the source alone. |
| `engines.py` | Runs SQL and returns rows. `DuckDBEngine` for local files, `BigQueryEngine` for BigQuery with a byte limit on every job. |
| `explain.py` | Compares the two sides key by key and gives every key that moved one or more causes. |
| `dbt.py` | Turns a simple dbt metric in `manifest.json` into a SQL query, so a query can be compared with the certified metric. |
| `guard.py` | Runs a list of key metrics on a base and a head database, fails when one moves more than its threshold, and explains it. |
| `report.py` | Prints the result for a terminal, a pull request comment, or a log. |
| `cli.py` | `reconcileql diff`, `reconcileql guard` and `reconcileql demo`. |

## Data flow

1. **Parse.** Each query is parsed into a small model. The aggregate (`SUM(x)`, `COUNT(*)`, `COUNT(x)`,
   `COUNT(DISTINCT key)`), the source in FROM, each JOIN with its type and ON condition, and the WHERE clause split on
   top level `AND`.
2. **Pick a key.** The key is the business entity being counted, for example `order_id`. The user can pass `--key`.
   If not, ReconcileQL picks a column that both sources share and that is close to unique.
3. **Per key totals.** For each side it runs one query that returns, per key, the number of rows that reached the
   aggregate, the sum of the contributions, and how many contributions were NULL. `SUM(x)` contributes `x`.
   `COUNT(*)` contributes 1. `COUNT(x)` contributes 1 or NULL.
4. **Compare.** The two per key tables are joined in Python. For every key the difference `B minus A` is known, and the
   differences add up to the full gap between the two numbers.
5. **Find the reason for each key.**
   - The key is on one side only. ReconcileQL runs the other side again without its WHERE clause, with each filter
     as a true or false column, and with inner joins turned into left joins plus a "matched" flag. The filter or
     join that removed the key is the reason.
   - The key is on both sides but reached the aggregate more times on one side. It counts rows for that key in the
     source alone. More rows after the joins than in the source means join fan-out. More rows in the source that are
     exact copies means duplicate rows. More rows that are different rows means a grain mismatch.
   - Same row count, different total. One side has NULL contributions means null handling. Otherwise the two metric
     expressions are different.
6. **Report.** The differences are grouped by cause and sorted by size. Each cause shows a few real rows as evidence.

## Cause names

| Cause | What it means |
|---|---|
| `join_fanout` | A join matches more than one row per key, so the key is counted more than once. |
| `join_drop` | An inner join finds no match, so the key is dropped. |
| `filter` | A filter on one side removes keys that the other side keeps. |
| `null_handling` | A filter or expression gives NULL for some rows, and those rows are lost. For example `status <> 'cancelled'` when status is NULL. |
| `time_window` | A filter on a date or timestamp removes keys. Different time zones, `BETWEEN` on a timestamp, `<` against `<=`. |
| `duplicates` | The source has exact copy rows for a key and only one side removes them. |
| `grain` | The source has several different rows per key, for example order lines, and a per order value is added up once per line. |
| `expression` | Same rows, different value per row. For example gross amount against net amount. |
| `missing_rows` | The key is not in the other side's source at all. Seen when two databases or two model versions are compared. |

## Design decisions

**Key level attribution, not clause guessing.** Comparing the SQL text can tell you that a filter is different. It
cannot tell you whether that filter matters on today's data, or by how much. Splitting the gap by key makes every
dollar traceable to rows, and the parts always add up to the gap.

**Each side runs on its own engine.** Per key results are merged in Python. This lets the same code compare two
queries on one database, one query on two databases (base and head in CI), or DuckDB against BigQuery.

**sqlglot for parsing and SQL generation.** Probe queries are built as syntax trees and printed in the target dialect,
so the same logic works on DuckDB and BigQuery.

**Small, fixed set of SQL shapes.** One number from `SUM` or `COUNT`, with joins and filters, and CTEs or subqueries
in FROM. Anything else gives a clear error instead of a wrong answer. `AVG`, `HAVING` and window functions in the
outer query are not supported yet.

**Cost limits on BigQuery.** Every BigQuery job sets `maximum_bytes_billed`. Probes for missing keys run only for the
keys that need a reason, in batches.

**Honest leftovers.** If the per key parts do not add up to the gap (for example a filter inside a CTE that the probes
cannot see), the report shows the unexplained part instead of hiding it.

## CI check

```mermaid
flowchart LR
    PR[pull request] --> BB[dbt build at base commit into base.duckdb]
    PR --> BH[dbt build at head commit into head.duckdb]
    BB --> GU[reconcileql guard]
    BH --> GU
    C[reconcileql.yml with key metrics and thresholds] --> GU
    GU --> S[step summary and exit code]
```

`reconcileql guard` reads a YAML file of key metrics. Each has a SQL query, a key and a threshold in percent. It runs
each metric on base and head. When a metric moves more than its threshold, it runs the explainer across the two
databases and writes a markdown report. The exit code is 1 so the check fails.

## Testing

1. Unit tests for parsing and probe SQL.
2. Small DuckDB fixtures, one per cause.
3. BigQuery is tested with a fake client that records the SQL and returns rows. The generated SQL is also parsed back
   with the BigQuery dialect. There are no live BigQuery tests in CI.
4. A benchmark of seeded disagreements with a script that scores which causes were found.
