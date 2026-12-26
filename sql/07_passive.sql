-- Outcome of each hypothetical passive order against crossing the spread at once.
-- All costs are relative to the midpoint when the order was placed; positive = worse.
CREATE OR REPLACE TABLE passive_outcomes AS
WITH base AS (
    SELECT p.*, g.grp,
           (p.bid + p.ask) / 2.0                                   AS mid0,
           p.ask - p.bid                                           AS spread0,
           -- Order book imbalance seen by the trader:
           -- positive = our own side is the thin one.
           p.side * (p.ask_sz - p.bid_sz) / (p.bid_sz + p.ask_sz)::DOUBLE AS obi,
           CASE WHEN p.side > 0 THEN p.ask_sz ELSE p.bid_sz END    AS opposite_sz,
           coalesce(nullif(p.fill_ts, -1), p.ts + 60000000000)     AS exit_ts
    FROM passive p JOIN stock_group g USING (symbol)
    WHERE p.ok = 1
), q60 AS (
    SELECT b.*, q.bid AS bid60, q.ask AS ask60
    FROM base b ASOF JOIN quotes q ON b.symbol = q.symbol AND b.ts + 60000000000 >= q.ts
), q10 AS (
    SELECT b.*, q.bid AS bid10, q.ask AS ask10
    FROM q60 b ASOF JOIN quotes q ON b.symbol = q.symbol AND b.ts + 10000000000 >= q.ts
), q1 AS (
    SELECT b.*, q.mid AS mid_after1
    FROM q10 b ASOF JOIN quotes q ON b.symbol = q.symbol AND b.exit_ts + 1000000000 >= q.ts
), marked AS (
    SELECT b.*, q.mid AS mid_after
    FROM q1 b ASOF JOIN quotes q ON b.symbol = q.symbol AND b.exit_ts + 10000000000 >= q.ts
)
SELECT symbol, grp, ts, side, shares, spread0, mid0, obi, queue_ahead,
       opposite_sz >= shares                                       AS touch_covers_order,
       least(floor((obi + 1) * 2.5), 4)::INT                       AS obi_bucket,
       least(spread0, 3)::INT                                      AS spread_bucket,
       fill_ts > 0                                                 AS filled,
       fill_ts > 0 AND fill_ts <= ts + 10000000000                 AS filled10,
       fill_ts > 0 AND fill_ts <= ts + 1000000000                  AS filled1,
       CASE WHEN fill_ts > 0 THEN (fill_ts - ts) / 1e9 END         AS fill_secs,
       spread0 / 2.0 / mid0 * 1e4                                  AS cross_now_bps,
       CASE WHEN fill_ts > 0 THEN -spread0 / 2.0
            ELSE side * ((CASE WHEN side > 0 THEN ask60 ELSE bid60 END) - mid0)
       END / mid0 * 1e4                                            AS wait_bps,
       CASE WHEN fill_ts > 0 AND fill_ts <= ts + 10000000000 THEN -spread0 / 2.0
            ELSE side * ((CASE WHEN side > 0 THEN ask10 ELSE bid10 END) - mid0)
       END / mid0 * 1e4                                            AS wait10_bps,
       -- after a fill: midpoint 10 s later against our price (negative = moved against us)
       CASE WHEN fill_ts > 0 THEN side * (mid_after - px) / mid0 * 1e4 END AS after_fill_bps,
       CASE WHEN fill_ts > 0 AND fill_ts <= ts + 1000000000
            THEN side * (mid_after1 - px) / mid0 * 1e4 END          AS after_fill1_bps
FROM marked;

ALTER TABLE passive_outcomes ADD COLUMN saving_bps DOUBLE;
UPDATE passive_outcomes SET saving_bps = cross_now_bps - wait_bps;
ALTER TABLE passive_outcomes ADD COLUMN saving10_bps DOUBLE;
UPDATE passive_outcomes SET saving10_bps = cross_now_bps - wait10_bps;

-- Queue length relative to what is normal for the stock.
CREATE OR REPLACE TABLE passive_queue AS
SELECT *, ntile(4) OVER (PARTITION BY symbol ORDER BY queue_ahead, ts, side) AS queue_quartile
FROM passive_outcomes;
