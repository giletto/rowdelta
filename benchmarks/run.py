"""Generate an interleaved book, time the CLI in a fresh process and check the result."""

import argparse
import json
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def generate(folder: Path, orders: int) -> tuple[Path, Path]:
    fills, settlements = folder / "fills.csv", folder / "settlements.csv"
    with fills.open("w", encoding="utf-8") as file:
        file.write("account,trade_date,order_id,fill_id,symbol,side,currency,quantity,price,fee\n")
        for suffix, sequence, values in (
            ("a", range(orders), "1.25,10,0.015"),
            ("b", reversed(range(orders)), "0.75,20,0.025"),
        ):
            for i in sequence:
                side = "SELL" if i % 2 else "BUY"
                file.write(f"A,2025-09-18,{i},{i}{suffix},NOVA,{side},EUR,{values}\n")
    with settlements.open("w", encoding="utf-8") as file:
        file.write("account,trade_date,order_id,symbol,side,currency,quantity,gross,fee,net_cash\n")
        for i in reversed(range(orders)):
            # Each twentieth order is a SELL with a one-cent fee discrepancy.
            if i % 20 == 19:
                values = "SELL,EUR,2,27.50,0.05,27.45"
            elif i % 2:
                values = "SELL,EUR,2,27.50,0.04,27.46"
            else:
                values = "BUY,EUR,2,27.50,0.04,-27.54"
            file.write(f"A,2025-09-18,{i},NOVA,{values}\n")
    return fills, settlements


def peak_rss_mib() -> float | None:
    if sys.platform not in ("linux", "darwin"):
        return None
    import resource

    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return round(peak / (1024**2 if sys.platform == "darwin" else 1024), 2)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orders", type=int, default=100_000)
    orders = parser.parse_args().orders
    if orders < 1:
        parser.error("--orders must be positive")
    with tempfile.TemporaryDirectory() as folder:
        inputs = generate(Path(folder), orders)
        command = [sys.executable, "-m", "rowdelta", *inputs, "-f", "json", "--limit", "0"]
        start = time.perf_counter()
        result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, check=True)
        seconds = time.perf_counter() - start
        report = json.loads(result.stdout)
        breaks = orders // 20
        expected_delta = f"-{breaks // 100}.{breaks % 100:02}" if breaks else "0.00"
        if (
            report["counts"]["matched"] != orders - breaks
            or report["counts"]["mismatched"] != breaks
            or report["counts"]["orders"] != orders
            or report["cash"]["EUR"]["delta"] != expected_delta
        ):
            raise RuntimeError("generated book did not reconcile as expected")
        print(
            json.dumps(
                {
                    "counts": report["counts"],
                    "input_bytes": sum(path.stat().st_size for path in inputs),
                    "wall_seconds": round(seconds, 3),
                    "input_rows_per_second": round(3 * orders / seconds),
                    "child_peak_rss_mib": peak_rss_mib(),
                    "python": platform.python_version(),
                    "sqlite": sqlite3.sqlite_version,
                    "system": platform.system(),
                    "machine": platform.machine(),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
