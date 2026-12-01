"""Turn a simple dbt metric from manifest.json into a SQL query.

Only simple metrics are supported. Their measure must use sum, count,
count_distinct or sum_boolean. Filters written with Dimension, TimeDimension and
Entity are rendered against the semantic model's own columns.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlglot

from reconcileql.errors import ReconcileError

_JINJA = re.compile(r"\{\{\s*(Dimension|TimeDimension|Entity)\(\s*'([^']+)'\s*(?:,\s*'([^']+)'\s*)?\)\s*\}\}")


@dataclass
class DbtMetric:
    name: str
    sql: str
    key: str | None
    relation: str


def _load(manifest: str | Path | dict[str, Any]) -> dict[str, Any]:
    if isinstance(manifest, dict):
        return manifest
    path = Path(manifest)
    if not path.exists():
        raise ReconcileError(f"manifest not found at {path}. Run `dbt parse` first")
    return json.loads(path.read_text())


def _find(items: dict[str, Any], name: str, what: str) -> dict[str, Any]:
    for node in items.values():
        if node.get("name") == name:
            return node
    raise ReconcileError(f"no {what} named {name} in the manifest")


def _render_filter(template: str, model: dict[str, Any], dialect: str) -> str:
    dims = {d["name"]: d.get("expr") or d["name"] for d in model.get("dimensions", [])}
    ents = {e["name"]: e.get("expr") or e["name"] for e in model.get("entities", [])}

    def column(ref: str) -> str:
        name = ref.split("__")[-1]
        if name in dims:
            return dims[name]
        if name in ents:
            return ents[name]
        raise ReconcileError(f"filter refers to {ref}, which is not a dimension of semantic model {model['name']}")

    def replace(match: re.Match[str]) -> str:
        kind, ref, grain = match.group(1), match.group(2), match.group(3)
        if kind == "Entity":
            return ents.get(ref.split("__")[-1], ref)
        col = column(ref)
        if kind == "TimeDimension" and grain:
            return sqlglot.transpile(f"DATE_TRUNC('{grain}', {col})", read="duckdb", write=dialect)[0]
        return col

    rendered = _JINJA.sub(replace, template)
    if "{{" in rendered:
        raise ReconcileError(f"could not render the metric filter {template!r}")
    return rendered


def metric_sql(manifest: str | Path | dict[str, Any], name: str, dialect: str = "duckdb") -> DbtMetric:
    data = _load(manifest)
    metric = _find(data.get("metrics", {}), name, "metric")
    if metric.get("type") != "simple":
        raise ReconcileError(f"metric {name} is {metric.get('type')}. Only simple metrics are supported")
    params = metric.get("type_params") or {}
    measure_ref = params.get("measure") or {}
    measure_name = measure_ref.get("name")
    if not measure_name:
        raise ReconcileError(f"metric {name} has no measure")

    model = None
    measure = None
    for sm in data.get("semantic_models", {}).values():
        for m in sm.get("measures", []):
            if m["name"] == measure_name:
                model, measure = sm, m
    if model is None or measure is None:
        raise ReconcileError(f"measure {measure_name} is not in any semantic model")

    expr = measure.get("expr") or measure["name"]
    agg = measure["agg"]
    if agg == "sum":
        agg_sql = f"SUM({expr})"
    elif agg == "count":
        agg_sql = f"COUNT({expr})"
    elif agg == "count_distinct":
        agg_sql = f"COUNT(DISTINCT {expr})"
    elif agg == "sum_boolean":
        agg_sql = f"SUM(CAST({expr} AS INT))"
    else:
        raise ReconcileError(f"measure {measure_name} uses {agg}, which cannot be split by key")

    rel = model["node_relation"]
    relation = f"{rel['schema_name']}.{rel['alias']}"
    filters = []
    for source in (metric.get("filter"), measure_ref.get("filter")):
        for wf in (source or {}).get("where_filters", []):
            filters.append(f"({_render_filter(wf['where_sql_template'], model, dialect)})")
    where = f" WHERE {' AND '.join(filters)}" if filters else ""
    key = None
    for ent in model.get("entities", []):
        if ent.get("type") == "primary":
            key = ent.get("expr") or ent["name"]
    sql = f"SELECT {agg_sql} AS {name} FROM {relation}{where}"
    return DbtMetric(name=name, sql=sql, key=key, relation=relation)
