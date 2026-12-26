"""Streaming decoder for Nasdaq TotalView-ITCH 5.0.

The 8 GB archive is never unpacked to disk: `pigz`/`gzip` streams it, a compiled
scanner keeps only order-book messages for the chosen stocks, and the result is
written as one Parquet file per stock.

File framing: 2-byte big-endian length, then the message. Every message starts
with type (1 byte), stock locate (2), tracking number (2), timestamp (6, ns
since midnight New York time).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from numba import njit

EVENT = np.dtype([
    ("ts", "i8"),       # ns since midnight
    ("ref", "i8"),      # order reference (match number for P / Q)
    ("ref2", "i8"),     # new order reference (U only)
    ("shares", "i8"),
    ("price", "i8"),    # 1/10,000 USD
    ("sym", "i2"),
    ("type", "u1"),
    ("side", "i1"),     # +1 buy, -1 sell, 0 not given
    ("flag", "u1"),     # C: printable Y/N, Q: cross type, H: trading state
])

CHUNK = 64 << 20
FLUSH = 2_000_000


@njit(cache=True)
def _be(b, i, n):
    v = np.int64(0)
    for k in range(n):
        v = (v << 8) | np.int64(b[i + k])
    return v


@njit(cache=True)
def scan(buf, n, wanted, targets, out, counts):
    """Scan whole messages in buf[:n]. Returns (bytes consumed, events written).

    wanted:  locate code -> symbol index, or -1. Filled from 'R' messages.
    targets: 8-byte space-padded symbols as integers.
    """
    i = 0
    k = 0
    while i + 2 <= n:
        ln = (int(buf[i]) << 8) | int(buf[i + 1])
        if i + 2 + ln > n:
            break
        m = i + 2
        i = m + ln
        t = buf[m]
        counts[t] += 1
        loc = (int(buf[m + 1]) << 8) | int(buf[m + 2])
        if t == 82:  # R: stock directory
            s = _be(buf, m + 11, 8)
            for j in range(targets.shape[0]):
                if targets[j] == s:
                    wanted[loc] = j
            continue
        w = wanted[loc]
        if w < 0:
            continue
        ref2 = shares = price = np.int64(0)
        side = 0
        flag = 0
        if t == 65 or t == 70:      # A, F: add order
            ref = _be(buf, m + 11, 8)
            side = 1 if buf[m + 19] == 66 else -1
            shares = _be(buf, m + 20, 4)
            price = _be(buf, m + 32, 4)
        elif t == 69 or t == 88:    # E: executed, X: partly cancelled
            ref = _be(buf, m + 11, 8)
            shares = _be(buf, m + 19, 4)
        elif t == 67:               # C: executed at a different price
            ref = _be(buf, m + 11, 8)
            shares = _be(buf, m + 19, 4)
            flag = buf[m + 31]
            price = _be(buf, m + 32, 4)
        elif t == 68:               # D: deleted
            ref = _be(buf, m + 11, 8)
        elif t == 85:               # U: replaced
            ref = _be(buf, m + 11, 8)
            ref2 = _be(buf, m + 19, 8)
            shares = _be(buf, m + 27, 4)
            price = _be(buf, m + 31, 4)
        elif t == 80:               # P: trade against a hidden order
            ref = _be(buf, m + 36, 8)
            shares = _be(buf, m + 20, 4)
            price = _be(buf, m + 32, 4)
        elif t == 81:               # Q: auction (cross) trade
            shares = _be(buf, m + 11, 8)
            price = _be(buf, m + 27, 4)
            ref = _be(buf, m + 31, 8)
            flag = buf[m + 39]
        elif t == 72:               # H: trading state
            ref = np.int64(0)
            flag = buf[m + 19]
        else:
            continue
        e = out[k]
        e["ts"] = _be(buf, m + 5, 6)
        e["ref"] = ref
        e["ref2"] = ref2
        e["shares"] = shares
        e["price"] = price
        e["sym"] = w
        e["type"] = t
        e["side"] = side
        e["flag"] = flag
        k += 1
    return i, k


def symbol_key(sym: str) -> int:
    return int.from_bytes(sym.ljust(8).encode("ascii"), "big")


def _table(ev: np.ndarray) -> pa.Table:
    return pa.table({c: np.ascontiguousarray(ev[c]) for c in EVENT.names if c != "sym"})


def extract(raw: Path, symbols: list[str], outdir: Path) -> dict[str, int]:
    """Stream `raw`, write outdir/{symbol}.parquet, return message counts by type."""
    outdir.mkdir(parents=True, exist_ok=True)
    unzip = shutil.which("pigz") or "gzip"
    proc = subprocess.Popen([unzip, "-dc", str(raw)], stdout=subprocess.PIPE, bufsize=0)
    targets = np.array([symbol_key(s) for s in symbols], dtype=np.int64)
    wanted = np.full(65536, -1, dtype=np.int64)
    counts = np.zeros(256, dtype=np.int64)
    buf = np.empty(CHUNK + 65536 + 2, dtype=np.uint8)
    out = np.empty(CHUNK // 14 + 1, dtype=EVENT)
    view = memoryview(buf)
    writers: dict[int, pq.ParquetWriter] = {}
    pending: list[np.ndarray] = []
    n_pending = 0
    have = 0

    def flush() -> None:
        nonlocal pending, n_pending
        if not pending:
            return
        ev = np.concatenate(pending)
        order = np.argsort(ev["sym"], kind="stable")   # keeps time order per stock
        ev = ev[order]
        cut = np.searchsorted(ev["sym"], np.arange(len(symbols) + 1))
        for j in range(len(symbols)):
            if cut[j + 1] > cut[j]:
                tb = _table(ev[cut[j]:cut[j + 1]])
                if j not in writers:
                    writers[j] = pq.ParquetWriter(outdir / f"{symbols[j]}.parquet", tb.schema,
                                                  compression="zstd")
                writers[j].write_table(tb)
        pending, n_pending = [], 0

    while True:
        got = proc.stdout.readinto(view[have:CHUNK])
        if not got:
            break
        have += got
        if have < CHUNK:
            continue
        used, k = scan(buf, have, wanted, targets, out, counts)
        buf[:have - used] = buf[used:have].copy()
        have -= used
        if k:
            pending.append(out[:k].copy())
            n_pending += k
        if n_pending > FLUSH:
            flush()
    used, k = scan(buf, have, wanted, targets, out, counts)
    if k:
        pending.append(out[:k].copy())
    flush()
    for w in writers.values():
        w.close()
    if proc.wait() != 0:
        raise RuntimeError("decompression failed: archive is damaged or incomplete")
    if used != have:
        raise RuntimeError(f"{have - used} trailing bytes: file ends inside a message")
    missing = [s for j, s in enumerate(symbols) if j not in writers]
    if missing:
        raise RuntimeError(f"no messages for {missing}")
    return {chr(t): int(c) for t, c in enumerate(counts) if c}


def load_events(path: Path) -> np.ndarray:
    tb = pq.read_table(path)
    ev = np.zeros(tb.num_rows, dtype=EVENT)
    for c in tb.column_names:
        ev[c] = tb[c].to_numpy()
    return ev
