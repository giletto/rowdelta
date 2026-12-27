"""Command-line interface. Publish output only after all records pass validation."""

import argparse
import json
import shutil
import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryFile

from .compare import reconcile
from .model import Break
from .render import html_report, json_report, text_report

_FORMATS = {"text": text_report, "json": json_report, "html": html_report}


@contextmanager
def _output(path: Path | None, streaming: bool) -> Iterator[Callable[[str], int]]:
    if path is None:
        if streaming:
            # A conflict can surface on the very last order. Avoid partial JSONL on stdout.
            with TemporaryFile(mode="w+", encoding="utf-8") as spool:
                yield spool.write
                spool.seek(0)
                shutil.copyfileobj(spool, sys.stdout)
        else:
            yield sys.stdout.write
        return

    temp = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as file:
            temp = Path(file.name)
            yield file.write
        temp.replace(path)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="rowdelta", description="Reconcile execution fills against order-level settlements."
    )
    parser.add_argument("fills", type=Path)
    parser.add_argument("settlements", type=Path)
    parser.add_argument("-f", "--format", choices=(*_FORMATS, "jsonl"), default="text")
    parser.add_argument(
        "-o", "--output", type=Path, help="replace this report file (default: stdout)"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="examples per category (default: 10, ignored for JSONL)",
    )
    parser.add_argument("--check", action="store_true", help="exit 1 on reconciliation breaks")
    args = parser.parse_args(argv)
    try:
        if args.limit < 0:
            raise ValueError("sample limit must be nonnegative")
        if args.output:
            if args.output.is_symlink() or (args.output.exists() and not args.output.is_file()):
                raise ValueError("output must be a regular file")
            if args.output.exists() and any(
                args.output.samefile(p) for p in (args.fills, args.settlements)
            ):
                raise ValueError("output would overwrite an input file")
        streaming = args.format == "jsonl"
        with _output(args.output, streaming) as write:
            if streaming:

                def emit(issue: Break) -> None:
                    write(json.dumps(issue.record(), ensure_ascii=False) + "\n")

                report = reconcile(args.fills, args.settlements, 0, emit)
            else:
                report = reconcile(args.fills, args.settlements, args.limit)
                write(_FORMATS[args.format](report) + "\n")
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f"rowdelta: {error}", file=sys.stderr)
        return 2
    return 1 if report.breaks and args.check else 0
