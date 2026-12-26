"""A slow, deliberately simple order book used only to check the fast one.

It shares no code with obq.book. Queues are plain lists of [ref, shares], and a
hypothetical order is an actual entry in the list rather than a counter.
"""
from collections import defaultdict


def replay(ev, samples=(), horizon=60 * 10**9, notional=5000):
    """samples: list of (ts, side). Returns (bbo rows, {sample index: fill ts or None})."""
    book = {1: defaultdict(list), -1: defaultdict(list)}
    where, rows, fills, live = {}, [], {}, {}
    samples = list(samples)
    nxt, prev_ts = 0, None

    def real(side, px):
        return sum(q for r, q in book[side][px] if not isinstance(r, tuple))

    def best(side):
        ps = [p for p in book[side] if real(side, p) > 0]
        return (max(ps) if side > 0 else min(ps)) if ps else None

    def place_until(ts):
        nonlocal nxt
        while nxt < len(samples) and samples[nxt][0] < ts:
            t0, s = samples[nxt]
            b, a = best(1), best(-1)
            fills[nxt] = None
            if b is not None and a is not None and b < a:
                px = b if s > 0 else a
                need = max(1, int(round(notional * 10000 / px)))
                live[nxt] = [t0, s, px, need]
                book[s][px].append([("me", nxt), 0])
            nxt += 1

    def drop(k):
        _, s, px, _ = live.pop(k)
        book[s][px] = [e for e in book[s][px] if e[0] != ("me", k)]

    def take(k, qty, ts):
        live[k][3] -= qty
        if live[k][3] <= 0:
            fills[k] = ts
            drop(k)

    def executed(side, px, qty, ts):
        for k in list(live):
            _, s, mypx, _ = live[k]
            if s != side:
                continue
            if (mypx - px) * s > 0:
                take(k, 10**12, ts)
            elif mypx == px:
                me = [e[0] for e in book[s][px]].index(("me", k))
                ahead = [r for r, _ in book[s][px][:me] if not isinstance(r, tuple)]
                if not ahead:
                    take(k, qty, ts)

    for e in ev:
        ts, t = int(e["ts"]), chr(e["type"])
        if prev_ts is not None and ts != prev_ts:
            b, a = best(1), best(-1)
            row = (b, real(1, b) if b else 0, a, real(-1, a) if a else 0)
            if not rows or rows[-1][1:] != row:
                rows.append((prev_ts, *row))
        place_until(ts)
        for k in [k for k in live if ts > live[k][0] + horizon]:
            drop(k)
        prev_ts = ts
        ref, sh, px = int(e["ref"]), int(e["shares"]), int(e["price"])
        side = int(e["side"])
        if t in "ECXDU":
            s, p = where[ref]
            entry = next(x for x in book[s][p] if x[0] == ref)
            if t in "EC":
                executed(s, px if t == "C" else p, sh, ts)
            entry[1] = 0 if t in "DU" else entry[1] - sh
            assert entry[1] >= 0
            if entry[1] == 0:
                book[s][p] = [x for x in book[s][p] if x[0] != ref]
                del where[ref]
                if not book[s][p]:
                    del book[s][p]
            side = s
        if t == "P":
            for s in (1, -1):
                executed(s, px, sh, ts)
        if t in "AFU":
            new = int(e["ref2"]) if t == "U" else ref
            book[side][px].append([new, sh])
            where[new] = (side, px)
            for k in list(live):
                if live[k][1] == -side and (live[k][2] - px) * live[k][1] >= 0:
                    take(k, sh, ts)
    return rows, fills
