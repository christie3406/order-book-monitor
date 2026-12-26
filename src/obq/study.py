"""Statistics for the passive-order study, computed from `passive_outcomes`."""
from __future__ import annotations

import pandas as pd

from .pipeline import bootstrap

NOON = 12 * 3600 * 10**9
# Illustrative gap between a taker fee paid and a maker rebate earned, cents per share.
FEE_GAPS = {"no fees": 0.0, "0.3 cents": 0.3, "0.5 cents": 0.5}


def summarise(con) -> dict[str, pd.DataFrame]:
    d = con.execute("SELECT * FROM passive_queue").df()
    for c in ("filled", "filled10", "filled1"):
        d[c] = d[c].astype(float)
    res = {}
    for name, frame, value in [
        ("fill", d, "filled"), ("fill1", d, "filled1"),
        ("saving", d, "saving_bps"), ("saving10", d, "saving10_bps"),
        ("cross", d, "cross_now_bps"), ("unfilled", d[d.filled == 0], "wait_bps"),
        ("after", d[d.filled == 1], "after_fill_bps"),
        ("after1", d[d.filled1 == 1], "after_fill1_bps"),
    ]:
        res[name] = bootstrap(frame, value, ["grp"])
        res[f"{name}_obi"] = bootstrap(frame, value, ["grp", "obi_bucket"])
    for name, value in [("fill", "filled"), ("saving", "saving_bps")]:
        res[f"{name}_queue"] = bootstrap(d, value, ["grp", "queue_quartile"])
    res["saving_spread"] = bootstrap(d, "saving_bps", ["spread_bucket"], min_orders=100)
    fees = []
    for label, gap in FEE_GAPS.items():
        # A filled passive order avoids the taker fee and may earn a rebate.
        x = d.assign(net=d.saving_bps + d.filled * gap / d.mid0 * 1e4)
        fees.append(bootstrap(x, "net", ["grp", "obi_bucket"]).assign(fee=label))
    res["fees"] = pd.concat(fees, ignore_index=True)
    res["rule"] = out_of_sample_rule(d)
    res["saving_stock"] = d.groupby(["grp", "symbol", "obi_bucket"], as_index=False)["saving_bps"].mean()
    return res


def out_of_sample_rule(d: pd.DataFrame) -> pd.DataFrame:
    """Learn before noon where waiting paid; test the rule after noon.

    The rule is one yes/no per stock group and imbalance bucket. Savings are
    measured against always crossing, whose saving is zero by definition.
    """
    am, pm = d[d.ts < NOON], d[d.ts >= NOON]
    per_stock = am.groupby(["grp", "obi_bucket", "symbol"])["saving_bps"].mean()
    wait = (per_stock.groupby(["grp", "obi_bucket"]).mean() > 0).rename("wait").reset_index()
    pm = pm.merge(wait, on=["grp", "obi_bucket"], how="left")
    pm["rule"] = pm.saving_bps.where(pm["wait"], 0.0)
    pm["gain"] = pm["rule"] - pm.saving_bps
    out = [bootstrap(pm, col, ["grp"]).assign(policy=name) for col, name in
           [("saving_bps", "always wait"), ("rule", "rule"), ("gain", "rule minus always wait")]]
    res = pd.concat(out, ignore_index=True)
    crossed = wait[~wait["wait"]].groupby("grp")["obi_bucket"].apply(lambda s: ",".join(map(str, s)))
    res["cross_buckets"] = res.grp.map(crossed).fillna("none")
    return res
