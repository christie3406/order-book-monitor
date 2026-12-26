"""SQL metrics against numbers worked out by hand on a two-quote day."""
import duckdb
import pandas as pd
import pytest

from obq.pipeline import bootstrap, run_sql_files

S = 10**9
O, C = 34200 * S, 57600 * S


@pytest.fixture(scope="module")
def con():
    con = duckdb.connect()
    half = O + 11700 * S
    frames = {
        # First half: 100.00 / 100.02, 300 x 100. Second half: 100.02 / 100.06, 100 x 100.
        "bbo": pd.DataFrame({"symbol": "X", "ts": [O - S, half], "bid": [10000, 10002],
                             "bid_sz": [300, 100], "ask": [10002, 10006], "ask_sz": [100, 100]}),
        # A buy sweeping two orders at once, then a hidden trade at the midpoint.
        "trades": pd.DataFrame({"symbol": "X", "ts": [half - 5 * S, half - 5 * S, O + 100 * S],
                                "price": [1000200, 1000200, 1000100], "shares": [60, 40, 50],
                                "aggressor": [1, 1, 0], "hidden": [0, 0, 1]}),
        "orders": pd.DataFrame({
            "symbol": "X", "ts_add": [O + S] * 4, "ts_end": [O + S + 10**7, O + 3 * S, O + 9 * S, -1],
            "price": 10000, "side": 1, "shares": 100, "executed": [0, 0, 100, 0],
            "remaining": [0, 0, 0, 100], "dist": [0, 0, 0, 1], "end": [68, 85, 69, 0], "is_replace": 0}),
        "depth": pd.DataFrame({"symbol": "X", "ts": [O], "bid5": [300], "ask5": [100]}),
        "crosses": pd.DataFrame({"symbol": "X", "ts": [O, C], "price": 1000000,
                                 "shares": [50, 200], "cross_type": ["O", "C"]}),
        # Buy filled after 5 s in calm market; buy never filled while the price rises.
        "passive": pd.DataFrame({
            "symbol": "X", "ts": [O + 10 * S, half - 30 * S], "side": 1, "ok": 1, "px": 10000,
            "shares": 50, "bid": 10000, "bid_sz": 300, "ask": 10002, "ask_sz": 100,
            "queue_ahead": 300, "ahead_end": 0, "fill_ts": [O + 15 * S, -1]}),
    }
    for name, df in frames.items():
        con.register("tmp", df)
        con.execute(f"CREATE TABLE {name} AS SELECT * FROM tmp")
        con.unregister("tmp")
    run_sql_files(con)
    return con


def one(con, q):
    return con.execute(q).fetchone()


def test_quoted_spread_is_time_weighted(con):
    spread, tick, secs = one(con, "SELECT spread_ticks, share_at_one_tick, secs_covered FROM m_quoted")
    assert spread == pytest.approx(3.0)         # half the day at 2, half at 4
    assert tick is None or tick == 0
    assert secs == pytest.approx(23400)


def test_effective_equals_realised_plus_impact(con):
    n, eff, rea, imp = one(con, "SELECT trades, effective_bps, realised_bps, impact_bps FROM m_costs")
    assert n == 1                               # two executions, one trade
    # paid 10002 against a mid of 10001; ten seconds later the mid is 10004
    assert eff == pytest.approx(2 * 1 / 10001 * 1e4)
    assert imp == pytest.approx(2 * 3 / 10001 * 1e4)
    assert eff == pytest.approx(rea + imp)


def test_order_endings(con):
    n, fill, canc, fast = one(con, """SELECT orders, share_any_fill, share_cancelled_unfilled,
                                      share_cancelled_100ms FROM m_orders""")
    assert (n, fill, canc, fast) == (4, 0.25, 0.5, 0.25)


def test_volume_split(con):
    total, hid, mid, close = one(con, "SELECT total, hidden_share, mid_share, closing_share FROM m_volume")
    assert total == 400
    assert hid == mid == pytest.approx(50 / 150)
    assert close == pytest.approx(0.5)


def test_passive_costs(con):
    a, b = con.execute("""SELECT cross_now_bps, wait_bps, saving_bps, after_fill_bps, obi,
                          obi_bucket FROM passive_outcomes ORDER BY ts""").fetchall()
    half = 1 / 10001 * 1e4
    assert a[:3] == pytest.approx((half, -half, 2 * half))       # filled: earns the spread
    assert a[3] == pytest.approx(half)                           # mid 10001 vs our 10000
    assert a[4:] == (-0.5, 1)                          # three times more shares on our side
    assert b[1] == pytest.approx((10006 - 10001) / 10001 * 1e4)  # had to buy at 100.06
    assert b[2] == pytest.approx(half - 5 * half)
    assert b[3] is None


def test_bootstrap_weights_stocks_equally():
    df = pd.DataFrame({"symbol": ["A"] * 90 + ["B"] * 10, "ts": 0, "g": 1, "v": [0.0] * 90 + [1.0] * 10})
    r = bootstrap(df, "v", ["g"], reps=200).iloc[0]
    assert r["mean"] == pytest.approx(0.5)
    assert r.lo == 0 and r.hi == 1
