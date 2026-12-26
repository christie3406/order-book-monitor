import gzip
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from reference import replay

from obq.book import rebuild
from obq.itch import EVENT, extract, load_events

S = 10**9


def ev(*rows):
    """rows: (seconds, type, ref, side, shares, dollars[, ref2])"""
    out = np.zeros(len(rows), EVENT)
    for o, r in zip(out, rows):
        t, ty, ref, side, sh, px = r[:6]
        o["ts"], o["type"], o["ref"], o["side"] = int(t * S), ord(ty), ref, side
        o["shares"], o["price"] = sh, round(px * 10000)
        o["ref2"] = r[6] if len(r) > 6 else 0
    return out


def run(events, samples=(), **kw):
    ts = np.array([int(t * S) for t, _ in samples], np.int64)
    sd = np.array([s for _, s in samples], np.int8)
    return rebuild(events, ts, sd, open_ns=0, close_ns=200 * S, notional=1000, **kw)


BASE = [(1, "A", 1, 1, 300, 10.00), (1, "A", 2, -1, 200, 10.02)]


def last_bbo(frames):
    r = frames["bbo"].iloc[-1]
    return int(r.bid), int(r.bid_sz), int(r.ask), int(r.ask_sz)


def test_add_partial_fill_cancel_delete():
    f, d = run(ev(*BASE, (2, "E", 1, 0, 100, 0), (3, "X", 1, 0, 50, 0)))
    assert last_bbo(f) == (1000, 150, 1002, 200)
    f, d = run(ev(*BASE, (2, "A", 3, 1, 70, 9.99), (3, "D", 1, 0, 0, 0)))
    assert last_bbo(f) == (999, 70, 1002, 200)
    assert d["unknown_ref"] == d["negative"] == d["crossed"] == 0


def test_replace_moves_price_and_counts_as_new_order():
    f, _ = run(ev(*BASE, (2, "U", 1, 0, 40, 10.01, 9), (3, "E", 9, 0, 10, 0)))
    assert last_bbo(f) == (1001, 30, 1002, 200)
    assert list(f["orders"].is_replace) == [0, 0, 1]


def test_trade_direction_is_opposite_to_resting_order():
    f, _ = run(ev(*BASE, (2, "E", 1, 0, 100, 0), (3, "E", 2, 0, 5, 0)))
    assert list(f["trades"].aggressor) == [-1, 1]
    assert list(f["trades"].price) == [100000, 100200]


def test_unknown_reference_is_reported():
    _, d = run(ev(*BASE, (2, "D", 77, 0, 0, 0)))
    assert d["unknown_ref"] == 1


# Hypothetical buy of 100 shares (USD 1,000 at 10.00) behind 300 displayed shares.
BUY = [(1.5, 1)]


def fill(*later, samples=BUY, **kw):
    f, d = run(ev(*BASE, *later, (190, "A", 99, 1, 1, 1.00)), samples, **kw)
    assert d["fifo_break"] == 0
    return f["passive"].iloc[0]


def test_queue_must_clear_first():
    p = fill((2, "E", 1, 0, 300, 0))
    assert (p.queue_ahead, p.ahead_end, p.fill_ts) == (300, 0, -1)


def test_fill_needs_enough_shares_behind_us():
    behind = (1.8, "A", 3, 1, 150, 10.00)
    p = fill(behind, (2, "E", 1, 0, 300, 0), (3, "E", 3, 0, 60, 0))
    assert p.fill_ts == -1
    p = fill(behind, (2, "E", 1, 0, 300, 0), (3, "E", 3, 0, 60, 0), (4, "E", 3, 0, 40, 0))
    assert p.fill_ts == 4 * S


def test_cancel_ahead_advances_queue_but_cancel_behind_does_not():
    p = fill((1.8, "A", 3, 1, 150, 10.00), (2, "X", 1, 0, 120, 0), (3, "D", 3, 0, 0, 0))
    assert p.ahead_end == 180


def test_trade_through_and_incoming_seller_fill_us():
    p = fill((1.8, "A", 3, 1, 50, 9.99), (2, "D", 1, 0, 0, 0), (3, "E", 3, 0, 10, 0))
    assert p.fill_ts == 3 * S
    p = fill((2, "D", 1, 0, 0, 0), (3, "A", 4, -1, 100, 10.00))
    assert p.fill_ts == 3 * S


def test_execution_at_better_hidden_price_does_not_fill_us():
    behind = (1.8, "A", 3, 1, 500, 10.00)
    p = fill(behind, (2, "D", 1, 0, 0, 0), (3, "C", 3, 0, 200, 10.01))
    assert p.fill_ts == -1
    p = fill(behind, (2, "D", 1, 0, 0, 0), (3, "C", 3, 0, 200, 10.00))
    assert p.fill_ts == 3 * S


def test_no_fill_after_horizon():
    p = fill((1.8, "A", 3, 1, 500, 10.00), (2, "D", 1, 0, 0, 0), (70, "E", 3, 0, 500, 0))
    assert p.fill_ts == -1


def test_fast_book_matches_simple_reference_on_random_messages():
    rng = np.random.default_rng(1)
    for trial in range(30):
        rows, live, ref = [], {}, 0
        for k in range(600):
            t = 1 + k * 0.05
            bid = max([p for s, p, _ in live.values() if s > 0], default=9.95)
            ask = min([p for s, p, _ in live.values() if s < 0], default=10.05)
            u = rng.random()
            if u < 0.5 or len(live) < 6:
                ref += 1
                s = 1 if rng.random() < 0.5 else -1
                d = int(rng.integers(0, 4)) / 100
                p = round(min(bid + 0.01, ask - 0.01) - d if s > 0 else max(ask - 0.01, bid + 0.01) + d, 2)
                q = int(rng.integers(1, 200))
                rows.append((t, "A", ref, s, q, p))
                live[ref] = (s, p, q)
            elif u < 0.75:                       # trade with the oldest best order
                s = 1 if rng.random() < 0.5 else -1
                side = {r: v for r, v in live.items() if v[0] == s}
                if not side:
                    continue
                bp = (max if s > 0 else min)(v[1] for v in side.values())
                r = min(r for r, v in side.items() if v[1] == bp)
                q = int(rng.integers(1, live[r][2] + 1))
                rows.append((t, "E", r, 0, q, 0))
                live[r] = (s, bp, live[r][2] - q)
                if live[r][2] == 0:
                    del live[r]
            else:
                r = int(rng.choice(list(live)))
                rows.append((t, "D", r, 0, 0, 0))
                del live[r]
        e = ev(*rows)
        samples = [(2 + 1.37 * k, 1 if k % 2 else -1) for k in range(15)]
        f, d = run(e, samples, horizon=10 * S)
        rows_ref, fills = replay(e, [(int(t * S), s) for t, s in samples], 10 * S, 1000)
        fast = {r.ts: (r.bid, r.bid_sz, r.ask, r.ask_sz) for r in f["bbo"].itertuples()}
        for ts, b, bs, a, as_ in rows_ref:
            assert fast[ts] == (b // 100 if b else 0, bs, a // 100 if a else 2_000_000, as_)
        for k, r in enumerate(f["passive"].itertuples()):
            assert (None if r.fill_ts < 0 else r.fill_ts) == fills[k]
        assert d["unknown_ref"] == d["negative"] == d["fifo_break"] == 0


def test_decoder_round_trip(tmp_path):
    def msg(t, loc, ts, body):
        m = t + struct.pack(">HH", loc, 0) + ts.to_bytes(6, "big") + body
        return struct.pack(">H", len(m)) + m

    def directory(loc, sym):
        return msg(b"R", loc, 5, sym.ljust(8).encode() + b" " * 20)

    data = directory(1, "OTHER") + directory(7, "AAPL")
    for loc, sym in ((1, b"OTHER   "), (7, b"AAPL    ")):
        data += msg(b"A", loc, 10, struct.pack(">Qc", 42, b"S") + struct.pack(">I", 100) + sym
                    + struct.pack(">I", 2_780_100))
    data += msg(b"E", 7, 11, struct.pack(">QIQ", 42, 30, 1))
    data += msg(b"C", 7, 12, struct.pack(">QIQcI", 42, 5, 2, b"N", 2_780_000))
    data += msg(b"U", 7, 13, struct.pack(">QQII", 42, 43, 60, 2_780_200))
    data += msg(b"P", 7, 14, struct.pack(">Qc", 0, b"B") + struct.pack(">I", 9) + b"AAPL    "
                + struct.pack(">IQ", 2_780_050, 3))
    data += msg(b"Q", 7, 15, struct.pack(">Q", 5000) + b"AAPL    " + struct.pack(">IQc", 2_780_000, 4, b"C"))
    raw = tmp_path / "x.gz"
    raw.write_bytes(gzip.compress(data))
    counts = extract(raw, ["AAPL"], tmp_path / "ev")
    assert counts["A"] == 2 and counts["R"] == 2
    e = load_events(tmp_path / "ev" / "AAPL.parquet")
    assert [chr(t) for t in e["type"]] == list("AECUPQ")
    assert list(e["ts"]) == [10, 11, 12, 13, 14, 15]
    assert list(e["shares"]) == [100, 30, 5, 60, 9, 5000]
    assert list(e["price"]) == [2_780_100, 0, 2_780_000, 2_780_200, 2_780_050, 2_780_000]
    assert e["side"][0] == -1 and e["ref2"][3] == 43
    assert chr(e["flag"][2]) == "N" and chr(e["flag"][5]) == "C"
