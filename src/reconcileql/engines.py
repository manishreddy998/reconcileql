"""Run SQL and get rows back. One small class per database."""

from __future__ import annotations

from typing import Any, Protocol


class Engine(Protocol):
    dialect: str

    def query(self, sql: str) -> tuple[list[str], list[tuple[Any, ...]]]: ...


class DuckDBEngine:
    dialect = "duckdb"

    def __init__(self, database: str = ":memory:", read_only: bool = False, connection: Any = None) -> None:
        import duckdb

        if connection is not None:
            self.con = connection
        else:
            self.con = duckdb.connect(database, read_only=read_only)
        self.statements = 0

    def query(self, sql: str) -> tuple[list[str], list[tuple[Any, ...]]]:
        self.statements += 1
        cur = self.con.execute(sql)
        cols = [d[0] for d in (cur.description or [])]
        return cols, cur.fetchall()


class BigQueryEngine:
    """Runs queries on BigQuery with a byte limit on every job.

    Pass `client` to use your own `google.cloud.bigquery.Client`, or a fake one in tests.
    """

    dialect = "bigquery"

    def __init__(
        self,
        project: str | None = None,
        client: Any = None,
        max_bytes_billed: int = 10 * 1024**3,
        location: str | None = None,
    ) -> None:
        if client is None:
            from google.cloud import bigquery

            client = bigquery.Client(project=project, location=location)
        self.client = client
        self.max_bytes_billed = max_bytes_billed
        self.location = location
        self.statements = 0

    def _job_config(self) -> Any:
        try:
            from google.cloud import bigquery
        except ImportError:
            return {"maximum_bytes_billed": self.max_bytes_billed}
        return bigquery.QueryJobConfig(maximum_bytes_billed=self.max_bytes_billed)

    def query(self, sql: str) -> tuple[list[str], list[tuple[Any, ...]]]:
        self.statements += 1
        job = self.client.query(sql, job_config=self._job_config(), location=self.location)
        result = job.result()
        cols = [f.name for f in result.schema]
        rows = [tuple(row.values()) for row in result]
        return cols, rows


def scalar(engine: Engine, sql: str) -> Any:
    _, rows = engine.query(sql)
    if not rows:
        return None
    return rows[0][0]
