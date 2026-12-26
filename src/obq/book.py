"""Order book reconstruction, with small hypothetical orders tracked in the queue.

One pass over a stock's messages produces:
  bbo      best bid/ask and displayed size, one row per change
  trades   every execution against a displayed or hidden order
  orders   one row per displayed order: entry, exit, how it ended
  depth    one-second snapshots of the top five price levels
  passive  the fate of each hypothetical passive order

Nasdaq matches displayed orders by price, then time. Orders are numbered in
arrival order here, so "ahead of me in the queue" means "smaller number".
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, types
from numba.typed import Dict

from .config import CLOSE_NS, OPEN_NS, ORDER_NOTIONAL, SEC

MAXC = 2_000_000            # highest price level tracked, in cents (USD 20,000)
MAX_ACTIVE = 64
LEVELS = 5

BBO = np.dtype([("ts", "i8"), ("bid", "i4"), ("bid_sz", "i8"), ("ask", "i4"), ("ask_sz", "i8")])
TRADE = np.dtype([("ts", "i8"), ("price", "i8"), ("shares", "i8"),
                  ("aggressor", "i1"), ("hidden", "i1")])
ORDER = np.dtype([("ts_add", "i8"), ("ts_end", "i8"), ("price", "i4"), ("side", "i1"),
                  ("shares", "i8"), ("executed", "i8"), ("remaining", "i8"),
                  ("dist", "i4"), ("end", "u1"), ("is_replace", "u1")])
DEPTH = np.dtype([("ts", "i8"), ("bid5", "i8"), ("ask5", "i8")])
PASSIVE = np.dtype([("ts", "i8"), ("side", "i1"), ("ok", "i1"), ("px", "i4"), ("shares", "i8"),
                    ("bid", "i4"), ("bid_sz", "i8"), ("ask", "i4"), ("ask_sz", "i8"),
                    ("queue_ahead", "i8"), ("ahead_end", "i8"), ("fill_ts", "i8")])

# diagnostic counters
UNKNOWN_REF, NEGATIVE, CROSSED, FIFO_BREAK, N_DIAG = 0, 1, 2, 3, 4


@njit(cache=True)
def _run(ev, sample_ts, sample_side, horizon, notional, open_ns, close_ns,
         bbo, trades, orders, depth, passive, diag):
    bids = np.zeros(MAXC + 1, np.int64)
    asks = np.zeros(MAXC + 1, np.int64)
    bb, ba = 0, MAXC                         # best bid / ask, in cents
    idx = Dict.empty(types.int64, types.int64)
    n_ord = n_bbo = n_tr = n_dep = 0
    active = np.empty(MAX_ACTIVE, np.int64)
    first_behind = np.empty(MAX_ACTIVE, np.int64)
    got = np.empty(MAX_ACTIVE, np.int64)
    n_act = 0
    sp = 0
    snap_ts = open_ns
    n = ev.shape[0]
    n_s = sample_ts.shape[0]

    for i in range(n + 1):
        ts = ev[i]["ts"] if i < n else close_ns + SEC

        # The book is complete up to the previous timestamp: record its state.
        if i > 0 and ts != ev[i - 1]["ts"]:
            bs, as_ = bids[bb], asks[ba]
            if n_bbo == 0 or bbo[n_bbo - 1]["bid"] != bb or bbo[n_bbo - 1]["ask"] != ba \
                    or bbo[n_bbo - 1]["bid_sz"] != bs or bbo[n_bbo - 1]["ask_sz"] != as_:
                r = bbo[n_bbo]
                r["ts"] = ev[i - 1]["ts"]
                r["bid"] = bb
                r["ask"] = ba
                r["bid_sz"] = bs
                r["ask_sz"] = as_
                n_bbo += 1
                if open_ns < ev[i - 1]["ts"] < close_ns and bb >= ba:
                    diag[CROSSED] += 1

        # Depth snapshots due before this message
        while snap_ts < ts and snap_ts < close_ns:
            b5 = a5 = 0
            c, k = bb, 0
            while c > 0 and k < LEVELS:
                if bids[c] > 0:
                    b5 += bids[c]
                    k += 1
                c -= 1
            c, k = ba, 0
            while c < MAXC and k < LEVELS:
                if asks[c] > 0:
                    a5 += asks[c]
                    k += 1
                c += 1
            r = depth[n_dep]
            r["ts"] = snap_ts
            r["bid5"] = b5
            r["ask5"] = a5
            n_dep += 1
            snap_ts += SEC

        # Hypothetical orders placed before this message
        while sp < n_s and sample_ts[sp] < ts:
            p = passive[sp]
            s = sample_side[sp]
            px = bb if s > 0 else ba
            p["ts"] = sample_ts[sp]
            p["side"] = s
            p["px"] = px
            p["bid"] = bb
            p["ask"] = ba
            p["bid_sz"] = bids[bb]
            p["ask_sz"] = asks[ba]
            p["queue_ahead"] = bids[px] if s > 0 else asks[px]
            p["ahead_end"] = p["queue_ahead"]
            p["fill_ts"] = -1
            p["ok"] = 1 if (bb > 0 and ba < MAXC and bb < ba) else 0
            if p["ok"]:
                p["shares"] = max(1, int(round(notional * 100 / px)))
                if n_act == MAX_ACTIVE:
                    raise RuntimeError("too many simultaneous hypothetical orders")
                active[n_act] = sp
                first_behind[n_act] = n_ord
                got[n_act] = 0
                n_act += 1
            sp += 1
        if i == n:
            break

        # Drop hypothetical orders whose horizon has passed
        a = 0
        while a < n_act:
            if ts > passive[active[a]]["ts"] + horizon:
                n_act -= 1
                active[a], first_behind[a], got[a] = active[n_act], first_behind[n_act], got[n_act]
            else:
                a += 1

        t = ev[i]["type"]
        shares = ev[i]["shares"]
        price = ev[i]["price"]

        # 1. Shares leaving the book: E, C, X, D and the old leg of U
        add_side, is_rep = 0, 0
        if t == 69 or t == 67 or t == 88 or t == 68 or t == 85:
            ref = ev[i]["ref"]
            if ref not in idx:
                diag[UNKNOWN_REF] += 1
                continue
            j = idx[ref]
            o = orders[j]
            side, c = o["side"], o["price"]
            is_exec = t == 69 or t == 67
            if t == 68 or t == 85:
                shares_out = o["remaining"]
            else:
                shares_out = shares
            o["remaining"] -= shares_out
            if is_exec:
                o["executed"] += shares_out
            if o["remaining"] < 0:
                diag[NEGATIVE] += 1
            if o["remaining"] <= 0:
                o["ts_end"] = ts
                o["end"] = t
                del idx[ref]
            if 0 < c < MAXC:
                if side > 0:
                    bids[c] -= shares_out
                    if bids[c] < 0:
                        diag[NEGATIVE] += 1
                    while bb > 0 and bids[bb] == 0:
                        bb -= 1
                else:
                    asks[c] -= shares_out
                    if asks[c] < 0:
                        diag[NEGATIVE] += 1
                    while ba < MAXC and asks[ba] == 0:
                        ba += 1

            if is_exec and not (t == 67 and ev[i]["flag"] == 78):   # 78 = 'N', not printable
                r = trades[n_tr]
                r["ts"] = ts
                r["price"] = price if t == 67 else np.int64(c) * 100
                r["shares"] = shares_out
                r["aggressor"] = -side
                r["hidden"] = 0
                n_tr += 1

            for a in range(n_act):
                p = passive[active[a]]
                if p["side"] != side:
                    continue
                if c == p["px"] and j < first_behind[a]:
                    p["ahead_end"] -= shares_out
                    continue
                if not is_exec:
                    continue
                # C messages trade at a better price than displayed (the order had a
                # hidden, more aggressive limit), so compare actual trade prices.
                gap = (np.int64(p["px"]) * 100 - (price if t == 67 else np.int64(c) * 100)) * side
                if gap > 0:
                    got[a] = p["shares"]            # traded at a worse price: we were filled
                elif gap == 0:
                    if p["ahead_end"] == 0:
                        got[a] += shares_out        # someone behind us traded: we would have
                    else:
                        diag[FIFO_BREAK] += 1
            if t == 85:
                add_side, is_rep = side, 1

        # 2. Trade against a hidden order
        elif t == 80:
            r = trades[n_tr]
            r["ts"] = ts
            r["price"] = price
            r["shares"] = shares
            r["aggressor"] = 0
            r["hidden"] = 1
            n_tr += 1
            for a in range(n_act):
                p = passive[active[a]]
                gap = (np.int64(p["px"]) * 100 - price) * p["side"]
                if gap > 0:
                    got[a] = p["shares"]
                elif gap == 0 and p["ahead_end"] == 0:
                    got[a] += shares                # displayed orders go before hidden ones
        elif t == 65 or t == 70:
            add_side = ev[i]["side"]

        # 3. Shares entering the book: A, F and the new leg of U
        if add_side != 0:
            c = int(price // 100)
            o = orders[n_ord]
            o["ts_add"] = ts
            o["ts_end"] = -1
            o["price"] = c
            o["side"] = add_side
            o["shares"] = shares
            o["remaining"] = shares
            o["executed"] = 0
            o["end"] = 0
            o["is_replace"] = is_rep
            o["dist"] = (bb - c) if add_side > 0 else (c - ba)
            idx[ev[i]["ref2"] if is_rep else ev[i]["ref"]] = n_ord
            n_ord += 1
            if 0 < c < MAXC:
                if add_side > 0:
                    bids[c] += shares
                    if c > bb:
                        bb = c
                else:
                    asks[c] += shares
                    if c < ba:
                        ba = c
            for a in range(n_act):
                p = passive[active[a]]
                if p["side"] == -add_side and (p["px"] - c) * p["side"] >= 0:
                    got[a] += shares                # would have traded with us on arrival

        # Record fills
        a = 0
        while a < n_act:
            p = passive[active[a]]
            if got[a] >= p["shares"]:
                p["fill_ts"] = ts
                n_act -= 1
                active[a], first_behind[a], got[a] = active[n_act], first_behind[n_act], got[n_act]
            else:
                a += 1
    return n_bbo, n_tr, n_ord, n_dep


def rebuild(ev: np.ndarray, sample_ts=None, sample_side=None, horizon: int = 60 * SEC,
            notional: float = ORDER_NOTIONAL, open_ns: int = OPEN_NS, close_ns: int = CLOSE_NS):
    """Replay one stock's messages. Returns (dict of DataFrames, diagnostics)."""
    if sample_ts is None:
        sample_ts, sample_side = np.empty(0, np.int64), np.empty(0, np.int8)
    ty = ev["type"]
    bbo = np.zeros(len(ev) + 1, BBO)
    trades = np.zeros(int(np.isin(ty, [67, 69, 80]).sum()) + 1, TRADE)
    orders = np.zeros(int(np.isin(ty, [65, 70, 85]).sum()) + 1, ORDER)
    depth = np.zeros((close_ns - open_ns) // SEC + 1, DEPTH)
    passive = np.zeros(len(sample_ts), PASSIVE)
    diag = np.zeros(N_DIAG, np.int64)
    nb, nt, no, nd = _run(ev, sample_ts, sample_side, horizon, float(notional), open_ns, close_ns,
                          bbo, trades, orders, depth, passive, diag)
    frames = {
        "bbo": pd.DataFrame(bbo[:nb]), "trades": pd.DataFrame(trades[:nt]),
        "orders": pd.DataFrame(orders[:no]), "depth": pd.DataFrame(depth[:nd]),
        "passive": pd.DataFrame(passive),
    }
    info = {"events": len(ev), "unknown_ref": int(diag[UNKNOWN_REF]),
            "negative": int(diag[NEGATIVE]), "crossed": int(diag[CROSSED]),
            "fifo_break": int(diag[FIFO_BREAK])}
    return frames, info
