"""Render one ledger with no external scripts, stylesheets or fonts."""

import json
from html import escape
from pathlib import Path

from .compare import Report
from .model import Break, money, net

_LABELS = {
    "matched": "Matched",
    "mismatched": "Mismatched",
    "fills_only": "Fills only",
    "settlement_only": "Settlement only",
}


def text_report(report: Report) -> str:
    counts = report.counts
    lines = [
        (
            f"{report.fills!r} ({counts['fills']} fills) vs "
            f"{report.settlements!r} ({counts['settlements']} settlements)"
        ),
        f"{counts['orders']} orders | {counts['matched']} matched | {report.breaks} breaks",
    ]
    for code in sorted(report.cash):
        cash = report.cash[code].record()
        lines.append(
            f"{code}  expected {cash['expected']}  reported {cash['reported']}  "
            f"delta {cash['delta']}  absolute gap {cash['absolute_gap']}"
        )
    for kind, samples in report.samples.items():
        if not counts[kind]:
            continue
        lines.append(f"\n{_LABELS[kind]} ({len(samples)} of {counts[kind]} shown)")
        for issue in samples:
            account, day, order = issue.key
            lines.append(f"  {account!r} {day} {order!r}  {', '.join(issue.reasons)}")
            for label, entry in (("expected", issue.expected), ("reported", issue.reported)):
                if entry:
                    values = entry.record()
                    lines.append(
                        f"    {label} {entry.side} {values['quantity']} {entry.symbol!r} "
                        f"{entry.currency}  gross {values['gross']}  fee {values['fee']}  "
                        f"net {values['net_cash']}"
                    )
    return "\n".join(lines)


def json_report(report: Report) -> str:
    return json.dumps(report.record(), ensure_ascii=False, indent=2)


def _cash(report: Report) -> str:
    if not report.cash:
        return ""
    rows: list[str] = []
    for code in sorted(report.cash):
        values = report.cash[code].record()
        rows.append(f"""<tr><th scope="row">{code}</th><td>{values["expected"]}</td>
        <td>{values["reported"]}</td><td class="delta">{values["delta"]}</td>
        <td>{values["absolute_gap"]}</td></tr>""")
    return f"""<section>
    <header><h2>Net cash</h2><span>Delta = reported − expected</span></header>
    <table class="cash" aria-label="Cash by currency">
    <thead><tr><th>CCY</th><th>Expected</th><th>Reported</th><th>Delta</th><th>Abs. gap</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table>
    <p>Absolute gap sums each order’s unsigned difference. Missing sides count as zero.</p>
    </section>"""


def _rows(issue: Break) -> str:
    account, day, order = issue.key
    entry = issue.expected or issue.reported
    assert entry is not None
    title = f"""<strong>{escape(order)}</strong>
        <small>{escape(account)} · {day}</small>
        <small>{escape(entry.symbol)} · {entry.side} · {entry.currency}</small>"""
    if issue.fill_count:
        title += f"<small>{issue.fill_count} fill{'s' if issue.fill_count != 1 else ''}</small>"
    expected = issue.expected.record() if issue.expected else {}
    reported = issue.reported.record() if issue.reported else {}
    rows: list[str] = []
    for reason in issue.reasons:
        field = reason.replace("_", " ").capitalize()
        if reason == "cash_equation":
            assert issue.reported is not None
            data = issue.reported
            old = money(net(data.side, data.gross, data.fee))
            new = money(data.net_cash)
            field = "Cash equation"
        elif reason in ("missing_fills", "missing_settlement"):
            field = "Net cash"
            old, new = expected.get("net_cash", "Missing"), reported.get("net_cash", "Missing")
        else:
            old, new = expected[reason], reported[reason]
        cells = ""
        if not rows:
            cells = f'<th scope="rowgroup" rowspan="{len(issue.reasons)}">{title}</th>'
        rows.append(f"""<tr>{cells}<td>{field}</td><td class="expected">{escape(old)}</td>
            <td class="reported">{escape(new)}</td></tr>""")
    return "<tbody>" + "".join(rows) + "</tbody>"


def _section(report: Report, kind: str) -> str:
    total, samples = report.counts[kind], report.samples[kind]
    if not total:
        return ""
    heading = f"""<header><h2>{_LABELS[kind]} orders</h2>
    <span>{len(samples):,} of {total:,} shown</span></header>"""
    table = ""
    if samples:
        table = f"""<table aria-label="{_LABELS[kind]} orders">
        <thead><tr><th>Order</th><th>Field</th><th>Expected</th><th>Reported</th></tr></thead>
        {"".join(_rows(issue) for issue in samples)}</table>"""
        if any("cash_equation" in issue.reasons for issue in samples):
            table += "<p>Cash equation checks reported net cash against the settlement’s own side, gross and fee.</p>"
    return f"<section>{heading}{table}</section>"


def report_body(report: Report) -> str:
    """Shared report fragment for the interactive demo and standalone HTML."""
    counts = report.counts
    stats = "".join(
        f'<div class="{kind}"><dt>{label}</dt><dd>{counts[kind]:,}</dd></div>'
        for kind, label in _LABELS.items()
    )
    bar = "".join(
        f'<span class="{kind}" style="flex-grow:{counts[kind]}"></span>'
        for kind in _LABELS
        if counts[kind]
    )
    sections = "".join(_section(report, kind) for kind in report.samples)
    if not sections:
        summary = "All orders match." if counts["orders"] else "No orders in either file."
        sections = f"<section><h2>{summary}</h2></section>"
    return f"""<p><b>{escape(report.fills)}</b> ({counts["fills"]:,} fills) <span>·</span>
<b>{escape(report.settlements)}</b> ({counts["settlements"]:,} settlements) <span>·</span>
{counts["orders"]:,} orders reviewed</p>
<dl>{stats}</dl>
<div class="bar" aria-hidden="true">{bar}</div>
{_cash(report)}{sections}
<footer>Order totals use half-even rounding to two decimal places. Counts include all orders.</footer>"""


def html_report(report: Report) -> str:
    css = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Settlement reconciliation · rowdelta</title>
<style>{css}</style>
</head>
<body><main>
<header class="masthead"><strong><i aria-hidden="true"></i>rowdelta</strong> Trade operations</header>
<h1>Settlement reconciliation</h1>
{report_body(report)}
</main></body></html>"""
