"""Profile core.analyse on the ALMA replay fixture, scaled up.

    .venv/bin/python scripts/profile_analysis.py [COPIES=16] [OUT_DIR=<tempdir>]

Concatenates COPIES copies of the fixture's orders.csv (Name suffixed per copy) into
OUT_DIR/big_orders.csv, times read_orders_csv and analyse, then prints the top 25
shopify_tool cumulative entries. Reads only the committed fixture, never production data.
"""

import cProfile
import json
import logging
import pstats
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from shopify_tool import core

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "replay" / "fixtures" / "ALMA" / "2026-10-05_8"


def main() -> None:
    copies = int(sys.argv[1]) if len(sys.argv) > 1 else 16
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.mkdtemp())
    out_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.WARNING)

    meta = json.loads((FIXTURE / "meta.json").read_text(encoding="utf-8"))
    config = json.loads((FIXTURE.parent / meta["config"]).read_text(encoding="utf-8"))
    baseline = json.loads((FIXTURE / "memory_baseline.json").read_text(encoding="utf-8"))
    mappings = config.get("column_mappings", {})

    base = core.read_orders_csv(FIXTURE / "orders.csv", mappings)
    frames = []
    for i in range(copies):
        copy = base.copy()
        copy["Name"] = copy["Name"].astype(str) + f"-{i}"
        frames.append(copy)
    big = pd.concat(frames, ignore_index=True)
    big_path = out_dir / "big_orders.csv"
    big.to_csv(big_path, index=False)

    t0 = time.perf_counter()
    orders = core.read_orders_csv(big_path, mappings)
    read_s = time.perf_counter() - t0
    print(f"rows={len(orders)} orders={orders['Name'].nunique()} read_orders_csv={read_s:.2f}s")

    stock = core.baseline_stock_df(baseline)

    def run() -> None:
        core.analyse(orders.copy(), stock, config, history_df=None, current_session="profile")

    t0 = time.perf_counter()
    run()
    print(f"analyse={time.perf_counter() - t0:.2f}s")

    profiler = cProfile.Profile()
    profiler.runcall(run)
    stats = pstats.Stats(profiler)
    alloc_cum = sum(ct for (_f, _l, name), (_cc, _nc, _tt, ct, _callers) in stats.stats.items()
                    if name == "_simulate_stock_allocation")
    print(f"_simulate_stock_allocation cumulative={alloc_cum:.2f}s")
    stats.sort_stats("cumulative").print_stats("shopify_tool", 25)


if __name__ == "__main__":
    main()
