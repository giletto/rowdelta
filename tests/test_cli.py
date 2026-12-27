import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class CliTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.fills = self.folder / "fills.csv"
        self.settlements = self.folder / "settlements.csv"
        self.fills.write_bytes((EXAMPLES / "fills.csv").read_bytes())
        self.settlements.write_bytes((EXAMPLES / "settlements.csv").read_bytes())

    def run_cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "rowdelta", self.fills, self.settlements, *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=ROOT,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        if code != 2:
            self.assertEqual(result.stderr, "")
        else:
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(result.stdout, "")
        return result

    def test_check_distinguishes_breaks_from_errors(self):
        self.assertIn("13 orders | 8 matched | 5 breaks", self.run_cli().stdout)
        self.run_cli("--check", code=1)
        self.run_cli("--limit", "-1", "--check", code=2)
        for path in (self.fills, self.settlements):
            path.write_bytes(path.read_bytes().splitlines()[0] + b"\n")
        self.run_cli("--check")
        self.assertEqual(self.run_cli("-f", "jsonl").stdout, "")

    def test_zero_limit_suppresses_values_in_summary_formats(self):
        for fmt in ("text", "json", "html"):
            result = self.run_cli("--limit", "0", "-f", fmt)
            for private in ("LDN-07", "F-100", "EX-1042", "NOVA", str(self.folder)):
                self.assertNotIn(private, result.stdout)
        body = json.loads(self.run_cli("--limit", "0", "-f", "json").stdout)
        self.assertEqual(body["reasons"]["net_cash"], 3)

    def test_jsonl_has_every_break_in_order(self):
        rows = self.run_cli("-f", "jsonl", "--limit", "0", "--check", code=1).stdout.splitlines()
        records = [json.loads(row) for row in rows]
        keys = [tuple(row["key"].values()) for row in records]
        self.assertEqual(len(keys), 5)
        self.assertEqual(keys, sorted(set(keys)))
        self.assertEqual(records[0]["expected"]["net_cash"], "-211.10")

    def test_html_escapes_identifiers(self):
        attack = "<script>alert(1)</script>"
        self.fills.write_text(self.fills.read_text().replace("NOVA", attack), encoding="utf-8")
        page = self.run_cli("-f", "html").stdout
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script", page.lower())
        self.assertIn("default-src 'none'", page)
        self.assertIn(".masthead", page)

    def test_output_replaced_only_on_success(self):
        report = self.folder / "report.json"
        report.write_text("old", encoding="utf-8")
        self.run_cli("-f", "json", "-o", report, "--check", code=1)
        self.assertEqual(json.loads(report.read_bytes())["counts"]["breaks"], 5)
        before = report.read_bytes()
        with self.fills.open("a", encoding="utf-8") as file:
            # Conflict on the final key in sort order, after earlier JSONL rows have been produced.
            file.write("NYC-12,2025-09-18,EX-1050,F-999,TARO,SELL,USD,1,1,0\n")
        self.run_cli("-f", "jsonl", code=2)
        self.run_cli("-f", "jsonl", "-o", report, code=2)
        self.assertEqual(report.read_bytes(), before)
        self.assertEqual(set(self.folder.iterdir()), {self.fills, self.settlements, report})

    def test_output_cannot_replace_source_or_alias(self):
        original = self.fills.read_bytes()
        self.run_cli("-o", self.fills, code=2)
        alias = self.folder / "alias"
        os.link(self.fills, alias)
        self.run_cli("-o", alias, code=2)
        self.assertEqual(original, self.fills.read_bytes())
        self.assertTrue(alias.samefile(self.fills))
