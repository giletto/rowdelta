"""Run the same comparison as the CLI, in the worker's temporary filesystem."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from rowdelta.compare import reconcile
from rowdelta.render import html_report, json_report, report_body

MAX_BYTES = 128 * 1024


def compare(inputs: dict[str, str]) -> dict:
    with TemporaryDirectory() as directory:
        fills = Path(directory, "fills.csv")
        settlements = Path(directory, "settlements.csv")
        for path in (fills, settlements):
            data = inputs[path.stem].encode("utf-8")
            if len(data) > MAX_BYTES:
                raise ValueError(f"{path.name} exceeds 128 KiB. Use the CLI for larger files.")
            path.write_bytes(data)
        lines = []
        report = reconcile(
            fills,
            settlements,
            on_break=lambda issue: lines.append(json.dumps(issue.record()) + "\n"),
        )
        return {
            "body": report_body(report),
            "html": html_report(report),
            "json": json_report(report),
            "jsonl": "".join(lines),
            "matched": report.counts["matched"],
            "breaks": report.breaks,
        }


def dispatch(raw: str) -> str:
    try:
        result = compare(json.loads(raw))
    except ValueError as error:
        return json.dumps({"error": str(error)[:300]})
    return json.dumps({"value": result})
