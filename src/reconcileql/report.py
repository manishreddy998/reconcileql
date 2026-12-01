"""Print a Report for a terminal, a pull request comment, or a log."""

from __future__ import annotations

import json
from typing import Any

from reconcileql.explain import Report


def fmt(value: float, money: bool = False, sign: bool = False) -> str:
    prefix = ""
    if sign and value > 0:
        prefix = "+"
    if value < 0:
        prefix = "-"
    v = abs(value)
    if money:
        return f"{prefix}${v:,.2f}"
    if float(v).is_integer():
        return f"{prefix}{int(v):,}"
    return f"{prefix}{v:,.2f}"


def _share(part: float, whole: float) -> str:
    if abs(whole) < 1e-12:
        return ""
    return f"{100 * part / whole:.1f}%"


def _mixed(report: Report) -> bool:
    return any(c.amount > 0 for c in report.causes) and any(c.amount < 0 for c in report.causes)


def _moved(report: Report) -> float:
    return sum(abs(c.amount) for c in report.causes)


def _show(value: Any) -> str:
    return "NULL" if value is None else str(value)


def _values(values: dict[str, Any]) -> str:
    return ", ".join(f"{k}={_show(v)}" for k, v in values.items())


def to_text(report: Report, label_a: str = "A", label_b: str = "B", money: bool = False) -> str:
    lines = ["ReconcileQL", ""]
    width = max(len(label_a), len(label_b), 15) + 4
    lines.append(f"  A  {label_a.ljust(width)}{fmt(report.value_a, money):>18}")
    lines.append(f"  B  {label_b.ljust(width)}{fmt(report.value_b, money):>18}")
    lines.append(f"     {'gap (B minus A)'.ljust(width)}{fmt(report.gap, money, sign=True):>18}")
    lines.append("")
    if abs(report.gap) < 1e-9 and not report.causes:
        lines.append("  The two queries agree. Nothing to explain.")
    else:
        mixed = _mixed(report)
        lines.append("Causes, largest first" + (" (share of all movement)" if mixed else ""))
        for i, c in enumerate(report.causes, 1):
            share = _share(abs(c.amount), _moved(report)) if mixed else _share(c.amount, report.gap)
            lines.append(
                f"  {i}  {c.title.ljust(28)}{fmt(c.amount, money, sign=True):>16}"
                f"  {share:>7}  {c.keys:,} {report.key} value(s)"
            )
        lines.append(
            f"     {'explained'.ljust(28)}{fmt(report.explained, money, sign=True):>16}"
            f"  {_share(report.explained, report.gap):>7}"
        )
        if abs(report.unexplained) > 1e-6 * max(1.0, abs(report.gap)):
            lines.append(f"     {'not explained'.ljust(28)}{fmt(report.unexplained, money, sign=True):>16}")
        if mixed:
            lines.append("")
            lines.append(
                f"  The causes pull in opposite directions. The gap of {fmt(report.gap, money, sign=True)} "
                f"hides {fmt(_moved(report), money)} of movement."
            )
        for c in report.causes:
            lines.append("")
            lines.append(f"{c.title}, top {len(c.evidence)} of {c.keys:,}")
            for e in c.evidence:
                lines.append(f"  {report.key} {e.key}  {fmt(e.amount, money, sign=True)}  {e.detail}")
                if e.values:
                    lines.append(f"      {_values(e.values)}")
    if report.sql_differences:
        lines.append("")
        lines.append("SQL differences")
        for d in report.sql_differences:
            lines.append(f"  {d}")
    for note in report.notes:
        lines.append("")
        lines.append(f"Note. {note}")
    lines.append("")
    lines.append(
        f"Key {report.key}, {report.keys_compared:,} values compared, {report.queries_run} queries, "
        f"{report.seconds:.2f} s"
    )
    return "\n".join(lines)


def to_markdown(report: Report, label_a: str = "A", label_b: str = "B", money: bool = False) -> str:
    out = [
        "| | Query | Value |",
        "|---|---|---:|",
        f"| A | `{label_a}` | {fmt(report.value_a, money)} |",
        f"| B | `{label_b}` | {fmt(report.value_b, money)} |",
        f"| | gap (B minus A) | **{fmt(report.gap, money, sign=True)}** |",
        "",
    ]
    if not report.causes:
        out.append("The two queries agree.")
        return "\n".join(out)
    mixed = _mixed(report)
    out += ["| Cause | Amount | Share | Keys |", "|---|---:|---:|---:|"]
    for c in report.causes:
        share = _share(abs(c.amount), _moved(report)) if mixed else _share(c.amount, report.gap)
        out.append(f"| {c.title} | {fmt(c.amount, money, sign=True)} | {share} | {c.keys:,} |")
    out.append(f"| explained | {fmt(report.explained, money, sign=True)} | {_share(report.explained, report.gap)} | |")
    if mixed:
        out += [
            "",
            f"The causes pull in opposite directions. Share is of all {fmt(_moved(report), money)} of movement.",
        ]
    for c in report.causes:
        out += ["", f"<details><summary>{c.title}, top {len(c.evidence)} of {c.keys:,}</summary>", ""]
        for e in c.evidence:
            extra = f" ({_values(e.values)})" if e.values else ""
            out.append(f"- `{report.key}={e.key}` {fmt(e.amount, money, sign=True)}. {e.detail}{extra}")
        out += ["", "</details>"]
    if report.sql_differences:
        out += ["", "SQL differences", "", "```"] + report.sql_differences + ["```"]
    return "\n".join(out)


def to_json(report: Report) -> str:
    return json.dumps(report.to_dict(), indent=2, default=str)
