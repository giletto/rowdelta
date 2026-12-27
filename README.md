# Rowdelta

**[Try the live reconciliation](https://giletto.github.io/rowdelta/)** · [Example CSVs](examples/) · [Comparison engine](rowdelta/compare.py)

Reconcile an execution log against an order-level settlement file, even when the
fills arrive out of order. A **break** is an order that disagrees across the
two files or appears on only one side.

The [example book](examples/) has a useful trap. Three USD orders differ by
−320.00, −125.00 and +159.80. The signed delta is −285.20, but the sum of
absolute differences is 604.80. Looking only at the final balance hides how
much of the discrepancy cancels out.

![Example reconciliation showing eight matches, five breaks, separate EUR and USD cash totals and order-level comparisons](docs/settlement.png)

## Try it in your browser

Select **Fix the €0.05 discrepancy**. The London order now matches, but the
New York order with the same ID still fails. Open **Edit CSVs** to change
the ledger yourself. **Export** saves the result in any of the three report
formats below. The example remains readable while the browser starts Python.

The demo uses the same SQLite queries, arithmetic and HTML renderer as the
CLI. A worker runs Python through [Pyodide](https://giletto.github.io/rowdelta/runtime.html)
so there is no server receiving CSVs. Its temporary filesystem lives in memory.
Use synthetic data up to 128 KiB per file. Reloading clears your changes.
Use the CLI for larger inputs.

## Run the example

Python 3.11+ with the standard `sqlite3` module is enough. Run from the checkout.
The inputs are synthetic. No account, network service or API key is involved.

```sh
python3 -m rowdelta examples/fills.csv examples/settlements.csv
python3 -m rowdelta examples/fills.csv examples/settlements.csv -f html -o settlement.html
```

Open `settlement.html` locally. The report includes its stylesheet and runs
without JavaScript. Expect **15 fills, 12 settlements, 13 order keys, 8 matches
and 5 breaks**. To inspect one break, look up order `EX-1042` for `LDN-07`.

| Fill | Quantity | Price | Fee |
| --- | ---: | ---: | ---: |
| F-100 | 1.5 | 42.10 | 0.075 |
| F-102 | 3.5 | 42.20 | 0.175 |

The two fills cost 210.85 in total. The fees add up to 0.25. For this buy,
expected cash is −211.10. The settlement reports a 0.30 fee and −211.15
cash, so the order gets two reasons, `fee` and `net_cash`. The same order ID
under `NYC-12` is a separate trade with a different problem.

For a console command usable outside the checkout, run `python3 -m pip install .`
in a virtual environment. This installs `rowdelta`. Building the package uses
setuptools. There are no third-party runtime dependencies.

## Automation

```sh
# Keep the totals and reason counts without row examples.
python3 -m rowdelta examples/fills.csv examples/settlements.csv -f json --limit 0

# Export every break for downstream review. The example intentionally exits 1.
python3 -m rowdelta examples/fills.csv examples/settlements.csv -f jsonl -o breaks.jsonl --check
```

| Option | Behavior |
| --- | --- |
| `-f`, `--format` | `text` (default), `html`, `json` or `jsonl`. |
| `--limit N` | First N examples **per break category**, default 10. Totals cover all records. JSONL always includes every break. |
| `-o`, `--output PATH` | Atomically replace a regular report file after validation. Default is stdout. Input files and symlink targets are protected when using this option. |
| `--check` | Return 1 after writing a valid report with breaks. Without this flag, valid runs return 0 even when breaks exist. Input, output and argument errors return 2. |

Summary JSON has `version: 1`, input basenames, `counts`, `reasons`, per-currency
`cash` and `samples`. JSONL has one object per broken order, sorted by account,
trade date and order ID, with no summary line. A clean book produces an empty
JSONL file. Each object contains `key`, `status`, `reasons`, `fill_count`, `expected`
and `reported`. A missing side is JSON `null`. Quantities and amounts are
decimal strings so consumers can retain exact precision.

**Data handling.** Reports can contain account IDs, symbols and amounts.
`--limit 0` suppresses order examples in summary formats. Filenames, counts and
cash totals remain visible. JSONL always contains record details. Use synthetic
files for public demos. Redirecting a shell command onto its own input can
truncate that input before the program starts. Use `-o` for file output.

## Input contract

Use UTF-8 comma-separated files with these exact headers in any order. An
initial UTF-8 BOM is accepted. Empty lines after the header are skipped. Quoted
commas work. Use single-line printable identifiers without surrounding spaces.
Identifiers are case-sensitive and preserve leading zeros.

**[Fills](examples/fills.csv)**

```csv
account,trade_date,order_id,fill_id,symbol,side,currency,quantity,price,fee
```

**[Settlements](examples/settlements.csv)**

```csv
account,trade_date,order_id,symbol,side,currency,quantity,gross,fee,net_cash
```

- The order key is `(account, trade_date, order_id)`. A settlement must be unique
  on this key. A fill must be unique on `(account, trade_date, fill_id)`, even
  across different orders. Duplicates fail the run. Diagnostics identify the
  source and line numbers.
- `trade_date` is a calendar date in `YYYY-MM-DD`. Each order’s fills must agree
  on `symbol`, `side` (`BUY` or `SELL`) and `currency` (three uppercase ASCII letters).
  Conflicts among fills make aggregation ambiguous and fail validation.
  Differences between a valid aggregate and the settlement become breaks.
- Use plain decimal notation with up to 30 integer digits. Quantity and price
  must be positive. Quantity, price and fill fees accept up to six fractional
  digits. Settlement gross, fee and net cash accept up to two. Only net cash can
  be negative. Extra columns, missing fields and invalid precision fail the run.

## Matching and rounding

This is an illustrative settlement convention. All currency codes use two
decimal places. There is no FX conversion, calendar adjustment, cancellation,
rebate, corporate action, cross-day matching or broker-specific fee model.

1. Sum the quantities, the unrounded products `quantity × price` and the
   unrounded fees for each order.
2. Round gross and fee **separately**, once per order, to the nearest cent with
   ties to even. Two fills at 86.005 each, quantity 1, produce 172.01 gross.
   Rounding each fill first would lose a cent.
3. Derive signed cash. A buy uses `−gross − fee`. A sell uses `gross − fee`.
4. Compare symbol, side, currency, quantity, gross, fee and net cash individually.
   The independent `cash_equation` reason means a settlement disagrees with its
   own side, gross and fee. That check also applies to settlement-only orders.
5. Classify each order once as `matched`, `mismatched`, `fills_only` or
   `settlement_only`. Missing sides produce `missing_settlement` or `missing_fills`.
   A broken order may have several reasons.
6. For each currency, sum reported minus expected cash and separately sum the
   absolute value of each order’s difference. A missing side contributes zero.
   A currency change therefore affects two separate currency buckets.

## Implementation and checks

[The reader](rowdelta/compare.py) stages both streams in a private temporary
SQLite directory. Primary keys supply sorted scans and a unique secondary
index catches duplicate fill IDs. Numeric values are stored as integer text
so SQLite cannot coerce large products to floating point. [Settlement math](rowdelta/model.py)
uses Python integers, with a scale of one million per quantity or price and
one trillion per product.

Two ordered cursors feed a streaming merge. An order only needs running totals
and its first fill’s metadata, regardless of the number of partial fills.
Index construction takes O(n log n) time and O(n) temporary storage. The merge
is linear in the number of records. Memory depends on SQLite’s page cache,
record sizes, currency buckets and the configured sample limit. JSONL to
stdout also uses a temporary spool so a late validation error cannot emit a
partial book. Temporary files are unencrypted and removed on normal exit.

```sh
python3 -m unittest discover -s tests -v
python3 benchmarks/run.py --orders 100000
```

The tests include a seeded independent `Decimal` calculation over 200 orders,
products beyond 64-bit range, duplicate IDs, interleaved partial fills, malformed
CSVs, output safety and HTML escaping.

The [benchmark](benchmarks/run.py) generates two fills per order and one
settlement, with a one-cent error every twentieth order. It checks the break
count and signed cash delta before printing timing and memory data. The timer
includes startup of a fresh Python process and excludes input generation. The benchmark uses summary JSON with no order samples. Peak RSS excludes temporary disk space.

### Measured scaling

Each row is one local run with Python 3.13.7 and SQLite 3.50.4 on macOS arm64.
To repeat the larger run, use `python3 benchmarks/run.py --orders 1000000`.

| Orders | Input rows | Input bytes | Breaks found | Wall time | Child peak RSS |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100,000 | 300,000 | 15,844,603 | 5,000 | 4.137 s | 24.38 MiB |
| 1,000,000 | 3,000,000 | 163,444,603 | 50,000 | 55.498 s | 25.52 MiB |

The larger run used about 1.14 MiB more peak resident memory while processing
ten times as many orders. The temporary index still grows with input size.
Runtime and memory vary with disk, cache state, build and data distribution.

## Build the browser demo

The site builder verifies the runtime and license files against pinned SHA-256
digests before packaging them alongside the application. The first build needs
network access. Playwright is only required for browser tests.

```sh
python3 demo/build.py
python3 -m http.server 8000 --bind 127.0.0.1 --directory dist/site
```

Open [the local demo](http://127.0.0.1:8000/). To run the tests in a separate
virtual environment, use the following commands.

```sh
python3 -m pip install playwright==1.66.1
python3 -m playwright install chromium
python3 demo/check_site.py
```

The checks serve the build under a subpath, compare all three downloads with
native Python, and exercise input errors, offline editing and narrow layouts.
Set `DEMO_URL=https://giletto.github.io/rowdelta/` to test the public deployment.
Only a passing push to the original main branch publishes the site.
