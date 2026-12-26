"""Pipeline stages: extract messages -> rebuild books -> load DuckDB -> run SQL."""
from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from . import config as cfg
from .book import rebuild
from .itch import extract, load_events
from .passive import schedule


TABLES = ("bbo", "trades", "orders", "depth", "passive", "crosses")


def run_extract() -> None:
    counts = extract(cfg.RAW, cfg.SYMBOLS, cfg.DERIVED / "events")
    (cfg.DERIVED / "message_counts.json").write_text(json.dumps(counts, indent=1))
    print(f"decoded {sum(counts.values()):,} messages")


def _one(job: tuple[int, str]) -> dict:
    j, sym = job
    ev = load_events(cfg.DERIVED / "events" / f"{sym}.parquet")
    ts, side = schedule(j)
    frames, info = rebuild(ev, ts, side, horizon=cfg.HORIZON_S * cfg.SEC)
    q = ev[ev["type"] == ord("Q")]
    frames["crosses"] = pd.DataFrame({
        "ts": q["ts"], "price": q["price"], "shares": q["shares"],
        "cross_type": [chr(f) for f in q["flag"]]}).astype({"cross_type": "str"})
    for name, df in frames.items():
        df.insert(0, "symbol", sym)
        path = cfg.DERIVED / name
        path.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path / f"{sym}.parquet", index=False, compression="zstd")
    halts = ev[(ev["type"] == ord("H")) & (ev["ts"] > cfg.OPEN_NS) & (ev["ts"] < cfg.CLOSE_NS)]
    return {"symbol": sym, **info, "halt_messages": len(halts)}


def run_books(workers: int = 3) -> pd.DataFrame:
    with ProcessPoolExecutor(workers) as ex:
        checks = pd.DataFrame(ex.map(_one, enumerate(cfg.SYMBOLS)))
    checks.to_csv(cfg.DERIVED / "book_checks.csv", index=False)
    print(checks.to_string(index=False))
    bad = checks[["unknown_ref", "negative"]].to_numpy().sum()
    if bad:
        raise RuntimeError(f"{bad} book consistency errors")
    return checks


def connect(path: Path | str) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(path))
    con.execute("SET memory_limit='4GB'; SET threads=6; SET preserve_insertion_order=false")
    return con


def run_sql_files(con: duckdb.DuckDBPyConnection, start: int = 1) -> None:
    for f in sorted(cfg.SQL.glob("*.sql")):
        if int(f.name[:2]) >= start:
            con.execute(f.read_text())
            print("ran", f.name)


def run_load() -> None:
    db = cfg.DERIVED / "obq.duckdb"
    db.unlink(missing_ok=True)
    con = connect(db)
    for t in TABLES:
        con.execute(f"CREATE TABLE {t} AS SELECT * FROM read_parquet('{cfg.DERIVED / t}/*.parquet')")
    run_sql_files(con)
    con.close()


def bootstrap(df: pd.DataFrame, value: str, by: list[str], reps: int = 1000,
              seed: int = cfg.SEED, min_orders: int = 1):
    """Mean and 95% interval of `value` per group, equal weight per stock.

    Resamples stocks, then 15-minute blocks within each stock. Orders placed close
    together share the same market conditions, so they are never resampled singly.
    Stocks with fewer than `min_orders` in a group are left out of that group.
    """
    rng = np.random.default_rng(seed)
    d = df.assign(block=(df["ts"] // (900 * cfg.SEC)).astype(int))
    syms, blocks = sorted(d.symbol.unique()), sorted(d.block.unique())
    out = []
    for key, g in d.groupby(by, observed=True):
        s = np.zeros((len(syms), len(blocks)))
        n = np.zeros_like(s)
        a = g.groupby(["symbol", "block"])[value].agg(["sum", "count"])
        ix = [syms.index(x) for x, _ in a.index], [blocks.index(b) for _, b in a.index]
        s[ix], n[ix] = a["sum"], a["count"]
        present = np.flatnonzero(n.sum(1) >= min_orders)
        s, n = s[present], n[present]
        draws = np.empty(reps)
        for r in range(reps):
            pick = rng.integers(0, len(present), len(present))
            bl = rng.integers(0, len(blocks), (len(present), len(blocks)))
            ss = np.take_along_axis(s[pick], bl, 1).sum(1)
            nn = np.take_along_axis(n[pick], bl, 1).sum(1)
            draws[r] = np.mean(ss[nn > 0] / nn[nn > 0])
        key = key if isinstance(key, tuple) else (key,)
        out.append({**dict(zip(by, key)), "mean": np.mean(s.sum(1) / n.sum(1)),
                    "lo": np.percentile(draws, 2.5), "hi": np.percentile(draws, 97.5),
                    "n": int(n.sum()), "stocks": len(present)})
    return pd.DataFrame(out)
