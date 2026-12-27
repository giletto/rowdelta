"""External sort, streaming fill aggregation and a full outer merge by order."""

import csv
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from heapq import merge
from itertools import chain, groupby
from operator import itemgetter
from pathlib import Path
from tempfile import TemporaryDirectory

from .model import CATEGORIES, MICRO, Break, Cash, Entry, Key, cents, classify, net, units

_COUNTS = ("fills", "settlements", "orders", "matched", *CATEGORIES)
_COMMON = ("account", "trade_date", "order_id", "symbol", "side", "currency", "quantity")
_FILLS = (*_COMMON, "fill_id", "price", "fee")
_SETTLEMENTS = (*_COMMON, "gross", "fee", "net_cash")
# Numeric strings stay TEXT to avoid SQLite coercing a large integer to REAL.
_SCHEMA = """
CREATE TABLE fills (
    account TEXT, trade_date TEXT, order_id TEXT, symbol TEXT, side TEXT,
    currency TEXT, quantity TEXT, fill_id TEXT, price TEXT, fee TEXT, line INTEGER,
    PRIMARY KEY(account, trade_date, order_id, fill_id),
    UNIQUE(account, trade_date, fill_id)
) WITHOUT ROWID;
CREATE TABLE settlements (
    account TEXT, trade_date TEXT, order_id TEXT, symbol TEXT, side TEXT,
    currency TEXT, quantity TEXT, gross TEXT, fee TEXT, net_cash TEXT, line INTEGER,
    PRIMARY KEY(account, trade_date, order_id)
) WITHOUT ROWID;
"""


def _parse(row: dict[str, str], fill: bool) -> tuple:
    for name in ("account", "order_id", "symbol", "fill_id"):
        if name in row:
            value = row[name]
            if not value or value != value.strip() or not value.isprintable():
                raise ValueError(f"invalid {name}, expected a printable, unpadded identifier")
    try:
        if date.fromisoformat(row["trade_date"]).isoformat() != row["trade_date"]:
            raise ValueError
    except ValueError as error:
        raise ValueError("invalid trade_date, expected YYYY-MM-DD") from error
    if row["side"] not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL")
    if not re.fullmatch("[A-Z]{3}", row["currency"]):
        raise ValueError("currency must be three uppercase letters")
    common = tuple(row[name] for name in _COMMON[:-1])
    quantity = str(units(row["quantity"], "quantity", 6, positive=True))
    if fill:
        price = str(units(row["price"], "price", 6, positive=True))
        fee = str(units(row["fee"], "fee", 6))
        return *common, quantity, row["fill_id"], price, fee
    totals = (str(units(row[name], name, 2)) for name in ("gross", "fee", "net_cash"))
    return *common, quantity, *totals


def _load(db: sqlite3.Connection, path: Path, *, fill: bool) -> int:
    fields = _FILLS if fill else _SETTLEMENTS
    table = "fills" if fill else "settlements"
    insert = f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?,?,?,?)"
    count = 0
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        try:
            header = next(reader, [])
            if len(header) != len(set(header)):
                raise ValueError("duplicate header name")
            if set(header) != set(fields):
                missing = sorted(set(fields) - set(header))
                extra = sorted(set(header) - set(fields))
                raise ValueError(f"missing columns {missing!r}, unexpected {extra!r}")
            for record in reader:
                if not record:
                    continue
                if len(record) != len(header):
                    raise ValueError(f"expected {len(header)} fields, found {len(record)}")
                row = dict(zip(header, record))
                values = _parse(row, fill)
                try:
                    db.execute(insert, (*values, reader.line_num))
                except sqlite3.IntegrityError as error:
                    key = "fill_id" if fill else "order_id"
                    line = db.execute(
                        f"SELECT line FROM {table} WHERE account=? AND trade_date=? AND {key}=?",
                        (row["account"], row["trade_date"], row[key]),
                    ).fetchone()[0]
                    raise ValueError(f"duplicate {key}, first seen on line {line}") from error
                count += 1
        except UnicodeDecodeError as error:
            raise ValueError(f"{path.name!r} is not valid UTF-8") from error
        except (csv.Error, ValueError) as error:
            raise ValueError(f"{path.name!r}, line {reader.line_num}: {error}") from error
    return count


Order = tuple[Key, int, Entry]


def _order_key(row: sqlite3.Row) -> Key:
    return Key(row["account"], row["trade_date"], row["order_id"])


def _executions(db: sqlite3.Connection, name: str) -> Iterator[Order]:
    cursor = db.execute("SELECT * FROM fills ORDER BY account, trade_date, order_id, fill_id")
    attributes = itemgetter("symbol", "side", "currency")
    for key, rows in groupby(cursor, _order_key):
        count = quantity = products = fees = 0
        first = next(rows)
        identity: tuple[str, str, str] = attributes(first)
        for row in chain((first,), rows):
            if attributes(row) != identity:
                raise ValueError(
                    f"{name!r}, lines {first['line']} and {row['line']}: "
                    "conflicting symbol, side or currency within an order"
                )
            count += 1
            size = int(row["quantity"])
            quantity += size
            products += size * int(row["price"])
            fees += int(row["fee"])
        gross, fee = cents(products, MICRO * MICRO), cents(fees, MICRO)
        cash = net(first["side"], gross, fee)
        yield key, count, Entry(*identity, quantity, gross, fee, cash)


def _settlements(db: sqlite3.Connection) -> Iterator[Order]:
    for row in db.execute("SELECT * FROM settlements ORDER BY account, trade_date, order_id"):
        values = (int(row[name]) for name in ("quantity", "gross", "fee", "net_cash"))
        yield _order_key(row), 0, Entry(row["symbol"], row["side"], row["currency"], *values)


@dataclass
class Report:
    fills: str
    settlements: str
    counts: Counter[str] = field(default_factory=Counter)
    reasons: Counter[str] = field(default_factory=Counter)
    cash: dict[str, Cash] = field(default_factory=lambda: defaultdict(Cash))
    samples: dict[str, list[Break]] = field(default_factory=lambda: {key: [] for key in CATEGORIES})

    @property
    def breaks(self) -> int:
        return self.counts["orders"] - self.counts["matched"]

    def record(self) -> dict:
        return {
            "version": 1,
            "fills": self.fills,
            "settlements": self.settlements,
            "counts": {**{key: self.counts[key] for key in _COUNTS}, "breaks": self.breaks},
            "reasons": dict(sorted(self.reasons.items())),
            "cash": {code: self.cash[code].record() for code in sorted(self.cash)},
            "samples": {
                kind: [item.record() for item in items] for kind, items in self.samples.items()
            },
        }

    def add_cash(self, expected: Entry | None, reported: Entry | None) -> None:
        # Missing sides are zero in their own currency. Never aggregate across currencies.
        for code in {entry.currency for entry in (expected, reported) if entry}:
            old = expected.net_cash if expected and expected.currency == code else 0
            new = reported.net_cash if reported and reported.currency == code else 0
            self.cash[code].add(old, new)


def reconcile(
    fills: Path, settlements: Path, limit: int = 10, on_break: Callable[[Break], None] | None = None
) -> Report:
    if limit < 0:
        raise ValueError("sample limit must be nonnegative")
    report = Report(fills.name, settlements.name)
    with (
        TemporaryDirectory(prefix="rowdelta-") as folder,
        closing(sqlite3.connect(Path(folder) / "ledger.sqlite3")) as db,
    ):
        db.row_factory = sqlite3.Row
        db.executescript(_SCHEMA)
        with db:
            report.counts["fills"] = _load(db, fills, fill=True)
            report.counts["settlements"] = _load(db, settlements, fill=False)

        by_key = itemgetter(0)
        orders = merge(_executions(db, fills.name), _settlements(db), key=by_key)
        for key, entries in groupby(orders, key=by_key):
            expected = reported = None
            fill_count = 0
            for _, count, entry in entries:
                if count:
                    fill_count, expected = count, entry
                else:
                    reported = entry
            report.counts["orders"] += 1
            report.add_cash(expected, reported)
            issue = classify(key, fill_count, expected, reported)
            if issue is None:
                report.counts["matched"] += 1
                continue
            report.counts[issue.status] += 1
            report.reasons.update(issue.reasons)
            samples = report.samples[issue.status]
            if len(samples) < limit:
                samples.append(issue)
            if on_break is not None:
                on_break(issue)
    return report
