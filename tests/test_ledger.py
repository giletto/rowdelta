"""A small independent Decimal oracle and targeted regression books."""

import csv
import random
import tempfile
import unittest
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

from rowdelta.compare import reconcile
from rowdelta.render import json_report

FILL_HEADER = "account,trade_date,order_id,fill_id,symbol,side,currency,quantity,price,fee"
SETTLEMENT_HEADER = "account,trade_date,order_id,symbol,side,currency,quantity,gross,fee,net_cash"
FILL = "A,2025-02-28,O1,F1,ALPHA,BUY,EUR,1,10,0.05"
SETTLEMENT = "A,2025-02-28,O1,ALPHA,BUY,EUR,1,10,0.05,-10.05"


class LedgerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.fills = Path(folder.name) / "fills.csv"
        self.settlements = Path(folder.name) / "settlements.csv"

    def book(self, fills=(), settlements=(), limit=10):
        for path, header, rows in (
            (self.fills, FILL_HEADER, fills),
            (self.settlements, SETTLEMENT_HEADER, settlements),
        ):
            path.write_text("\n".join((header, *rows)), encoding="utf-8")
        return reconcile(self.fills, self.settlements, limit)

    def test_example_cash_and_discrepancy_reasons(self):
        examples = Path(__file__).resolve().parents[1] / "examples"
        report = reconcile(examples / "fills.csv", examples / "settlements.csv").record()
        self.assertEqual(
            report["counts"],
            {
                "fills": 15,
                "settlements": 12,
                "orders": 13,
                "matched": 8,
                "mismatched": 3,
                "fills_only": 1,
                "settlement_only": 1,
                "breaks": 5,
            },
        )
        self.assertEqual(
            report["cash"]["USD"],
            {
                "expected": "3094.75",
                "reported": "2809.55",
                "delta": "-285.20",
                "absolute_gap": "604.80",
            },
        )
        self.assertEqual(report["cash"]["EUR"]["delta"], "-300.05")
        self.assertEqual(report["reasons"]["net_cash"], 3)
        self.assertEqual(
            [row["reasons"] for row in report["samples"]["mismatched"]],
            [
                ["fee", "net_cash"],
                ["quantity", "gross", "net_cash"],
                ["net_cash", "cash_equation"],
            ],
        )

    def test_matching_orders_with_reused_ids_by_account_and_day(self):
        fills = [FILL, FILL.replace("A,", "B,", 1), FILL.replace("02-28", "03-01")]
        reports = [
            SETTLEMENT,
            SETTLEMENT.replace("A,", "B,", 1),
            SETTLEMENT.replace("02-28", "03-01"),
        ]
        report = self.book(fills, reversed(reports))
        self.assertEqual(report.counts["matched"], 3)
        self.assertFalse(report.breaks)

    def test_ties_round_at_order_level(self):
        fills = [
            "A,2024-02-29,O1,F1,BETA,SELL,USD,1,10.005,0.005",
            "A,2024-02-29,O2,F2,BETA,SELL,USD,1,10.015,0.015",
            "A,2024-02-29,O3,F3,BETA,BUY,USD,1,10.005,0.005",
            "A,2024-02-29,O3,F4,BETA,BUY,USD,1,10.005,0.005",
        ]
        entries = [item.expected.record() for item in self.book(fills).samples["fills_only"]]
        self.assertEqual([entry["gross"] for entry in entries], ["10.00", "10.02", "20.01"])
        self.assertEqual([entry["fee"] for entry in entries], ["0.00", "0.02", "0.01"])
        self.assertEqual([entry["net_cash"] for entry in entries], ["10.00", "10.00", "-20.02"])

    def test_fractional_products_just_below_and_above_half_cent(self):
        fills = [
            "A,2024-02-29,O1,F1,BETA,SELL,USD,0.001,4.999999,0",
            "A,2024-02-29,O2,F2,BETA,SELL,USD,0.001,5.000001,0",
        ]
        orders = self.book(fills).samples["fills_only"]
        gross = {item.key.order_id: item.expected.record()["gross"] for item in orders}
        self.assertEqual(gross, {"O1": "0.00", "O2": "0.01"})

    def test_products_and_sums_larger_than_sqlite_integer(self):
        large = "999999999999999999999999999999"
        fill = f"A,2025-02-28,O1,F1,ALPHA,BUY,EUR,{large},{large},0.01"
        issue = self.book([fill, fill.replace("F1", "F2")]).samples["fills_only"][0].record()
        expected = issue["expected"]
        self.assertEqual(expected["quantity"], str(2 * int(large)))
        self.assertEqual(expected["net_cash"], f"-{2 * int(large) ** 2}.02")

    def test_equal_net_cash_cannot_hide_component_breaks(self):
        reported = SETTLEMENT.replace("10,0.05", "9.95,0.10")
        report = self.book([FILL], [reported])
        self.assertEqual(report.samples["mismatched"][0].reasons, ["gross", "fee"])
        self.assertEqual(report.cash["EUR"].absolute_gap, 0)

    def test_a_bad_settlement_equation_is_independent_of_matching(self):
        incorrect = SETTLEMENT.replace("10,0.05", "10,0.10")
        orphan = self.book([], [incorrect])
        self.assertEqual(
            orphan.samples["settlement_only"][0].reasons, ["missing_fills", "cash_equation"]
        )
        report = self.book([FILL], [incorrect])
        self.assertEqual(report.samples["mismatched"][0].reasons, ["fee", "cash_equation"])

    def test_currency_mismatch_does_not_convert_or_net(self):
        report = self.book([FILL], [SETTLEMENT.replace("EUR", "USD")])
        self.assertEqual(report.samples["mismatched"][0].reasons, ["currency"])
        balances = report.record()["cash"]
        self.assertEqual(balances["USD"]["delta"], "-10.05")
        self.assertEqual(balances["EUR"]["delta"], "10.05")

    def test_side_and_symbol_checked_even_with_reported_formula_consistent(self):
        other = SETTLEMENT.replace("ALPHA,BUY", "GAMMA,SELL").replace("-10.05", "9.95")
        issue = self.book([FILL], [other]).samples["mismatched"][0]
        self.assertEqual(issue.reasons, ["symbol", "side", "net_cash"])

    def test_quoted_keys_bom_blank_lines_and_reordered_headers(self):
        source = FILL.replace("A,", '"A,①",', 1)
        matching = SETTLEMENT.replace("A,", '"A,①",', 1)
        self.fills.write_text("\ufeff" + FILL_HEADER + "\r\n\r\n" + source, encoding="utf-8")
        with self.settlements.open("w", newline="", encoding="utf-8") as file:
            for row in csv.reader([SETTLEMENT_HEADER, matching]):
                csv.writer(file).writerow(reversed(row))
        self.assertEqual(reconcile(self.fills, self.settlements).counts["matched"], 1)

    def test_deterministic_output_and_sampling(self):
        fills = [FILL.replace("O1", order).replace("F1", order) for order in ("Z", "M", "A")]
        first = self.book(fills, [SETTLEMENT], 1)
        second = self.book(reversed(fills), [SETTLEMENT], 1)
        self.assertEqual(json_report(first), json_report(second))
        self.assertEqual(first.counts["fills_only"], 3)
        self.assertEqual([issue.key.order_id for issue in first.samples["fills_only"]], ["A"])
        self.assertEqual(first.reasons["missing_settlement"], 3)

    def test_randomized_decimal_reference(self):
        # Independent decimal math and generation order to catch scaling/merge mistakes.
        rng = random.Random(913)
        fills, settlements = [], []
        for index in range(200):
            side = rng.choice(["BUY", "SELL"])
            quantity = gross = fee = Decimal(0)
            for leg in range(rng.randint(1, 7)):
                q = Decimal(rng.randint(1, 10**8)) / 10**6
                p = Decimal(rng.randint(1, 10**9)) / 10**6
                f = Decimal(rng.randint(0, 10**5)) / 10**6
                quantity += q
                gross += q * p
                fee += f
                fills.append(f"A,2025-02-28,{index},{index}-{leg},Z,{side},USD,{q:f},{p:f},{f:f}")
            gross = gross.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
            fee = fee.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
            cash = gross - fee if side == "SELL" else -gross - fee
            settlements.append(
                f"A,2025-02-28,{index},Z,{side},USD,{quantity:f},{gross},{fee},{cash}"
            )
        rng.shuffle(fills)
        rng.shuffle(settlements)
        report = self.book(fills, settlements)
        self.assertEqual(report.counts["matched"], 200)
        self.assertFalse(report.breaks)

    def test_header_only_book(self):
        report = self.book()
        self.assertEqual(report.counts["orders"], 0)
        self.assertEqual(report.record()["cash"], {})

    def test_duplicate_fill_across_orders_and_duplicate_settlement(self):
        with self.assertRaisesRegex(ValueError, "line 3: duplicate fill_id, first seen on line 2"):
            self.book([FILL, FILL.replace("O1", "O2")])
        with self.assertRaisesRegex(ValueError, "line 3: duplicate order_id, first seen on line 2"):
            self.book([], [SETTLEMENT, SETTLEMENT])

    def test_disagreeing_fills_are_invalid(self):
        for old, new in (("BUY", "SELL"), ("EUR", "USD"), ("ALPHA", "BETA")):
            with self.subTest(field=old), self.assertRaisesRegex(ValueError, "conflicting"):
                self.book([FILL, FILL.replace("F1", "F2").replace(old, new)])

    def test_invalid_values(self):
        cases = [
            ("A,", " ,"),
            ("O1", " O1"),
            ("02-28", "02-29"),
            ("F1", ""),
            ("F1", "A\x00"),
            ("ALPHA", "A\u202e"),
            ("BUY", "Buy"),
            ("EUR", "EuR"),
            (",1,", ",0,"),
            (",10,", ",0,"),
            (",10,", ",1e3,"),
            (",10,", ",1.0000001,"),
            ("0.05", "-0.05"),
            ("0.05", "NaN"),
            ("0.05", "1" * 31),
        ]
        for old, new in cases:
            with self.subTest(value=new), self.assertRaisesRegex(ValueError, "line 2:"):
                self.book([FILL.replace(old, new)])
        with self.assertRaisesRegex(ValueError, "invalid net_cash"):
            self.book([], [SETTLEMENT.replace("-10.05", "-10.050")])

    def test_malformed_input(self):
        self.book()
        for content, reason in (
            ("", "missing columns"),
            (FILL_HEADER.replace("side", "symbol"), "duplicate header"),
            (FILL_HEADER.replace("price", "gross"), "unexpected"),
            (FILL_HEADER + "\nA,B", "expected 10 fields"),
            (FILL_HEADER + '\n"unterminated', "unexpected end"),
        ):
            self.fills.write_text(content, encoding="utf-8")
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                reconcile(self.fills, self.settlements)
        self.fills.write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "valid UTF-8"):
            reconcile(self.fills, self.settlements)
