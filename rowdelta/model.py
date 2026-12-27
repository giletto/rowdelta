"""Exact settlement arithmetic and break classification for one synthetic ledger."""

import re
from dataclasses import dataclass
from typing import NamedTuple

MICRO = 10**6
CATEGORIES = ("mismatched", "fills_only", "settlement_only")


def units(text: str, field: str, places: int, *, positive: bool = False) -> int:
    """Parse a fixed-point value without binary floats or decimal context rounding."""
    negative = text.startswith("-") and field == "net_cash"
    value = text[1:] if negative else text
    if not re.fullmatch(rf"[0-9]{{1,30}}(?:\.[0-9]{{1,{places}}})?", value):
        raise ValueError(f"invalid {field}, expected a decimal with at most {places} places")
    whole, _, fraction = value.partition(".")
    amount = int(whole + fraction.ljust(places, "0"))
    if positive and not amount:
        raise ValueError(f"{field} must be positive")
    return -amount if negative else amount


def cents(amount: int, scale: int) -> int:
    """Round a nonnegative aggregate to cents, with exact ties going to even."""
    divisor = scale // 100
    quotient, remainder = divmod(amount, divisor)
    up = 2 * remainder > divisor or (2 * remainder == divisor and quotient % 2 == 1)
    return quotient + int(up)


def money(amount: int) -> str:
    whole, fraction = divmod(abs(amount), 100)
    return f"{'-' if amount < 0 else ''}{whole}.{fraction:02}"


def net(side: str, gross: int, fee: int) -> int:
    return (gross if side == "SELL" else -gross) - fee


class Key(NamedTuple):
    account: str
    trade_date: str
    order_id: str


class Entry(NamedTuple):
    symbol: str
    side: str
    currency: str
    quantity: int  # millionths
    gross: int  # cents, as are fee and net_cash
    fee: int
    net_cash: int

    def record(self) -> dict[str, str]:
        whole, fraction = divmod(self.quantity, MICRO)
        return {
            "symbol": self.symbol,
            "side": self.side,
            "currency": self.currency,
            "quantity": f"{whole}.{fraction:06}".rstrip("0").rstrip("."),
            "gross": money(self.gross),
            "fee": money(self.fee),
            "net_cash": money(self.net_cash),
        }


@dataclass(frozen=True)
class Break:
    key: Key
    status: str
    reasons: list[str]
    fill_count: int
    expected: Entry | None
    reported: Entry | None

    def record(self) -> dict:
        return {
            "key": self.key._asdict(),
            "status": self.status,
            "reasons": self.reasons,
            "fill_count": self.fill_count,
            "expected": self.expected.record() if self.expected else None,
            "reported": self.reported.record() if self.reported else None,
        }


def classify(
    key: Key, fill_count: int, expected: Entry | None, reported: Entry | None
) -> Break | None:
    if expected is None:
        status, reasons = "settlement_only", ["missing_fills"]
    elif reported is None:
        status, reasons = "fills_only", ["missing_settlement"]
    else:
        status = "mismatched"
        reasons = [name for name, a, b in zip(Entry._fields, expected, reported) if a != b]
    if reported and reported.net_cash != net(reported.side, reported.gross, reported.fee):
        reasons.append("cash_equation")
    if not reasons:
        return None
    return Break(key, status, reasons, fill_count, expected, reported)


@dataclass
class Cash:
    expected: int = 0
    reported: int = 0
    absolute_gap: int = 0

    def add(self, expected: int, reported: int) -> None:
        self.expected += expected
        self.reported += reported
        self.absolute_gap += abs(reported - expected)

    def record(self) -> dict[str, str]:
        return {
            "expected": money(self.expected),
            "reported": money(self.reported),
            "delta": money(self.reported - self.expected),
            "absolute_gap": money(self.absolute_gap),
        }
