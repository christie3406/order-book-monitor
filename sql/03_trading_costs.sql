-- One incoming order can hit several resting orders at the same instant.
-- Those executions are grouped into one trade, then matched to the quote
-- standing just before it and to the quote 10 seconds later.
CREATE OR REPLACE TABLE trade_costs AS
WITH parent AS (
    SELECT symbol, ts, aggressor, hidden,
           sum(shares)                         AS shares,
           sum(price * shares) / sum(shares) / 100.0 AS px      -- cents
    FROM trades
    WHERE ts > open_ns() AND ts < close_ns()
    GROUP BY ALL
), before AS (
    SELECT p.*, q.mid, q.spread
    FROM parent p ASOF JOIN quotes q
      ON p.symbol = q.symbol AND p.ts > q.ts
), signed AS (
    SELECT * EXCLUDE (aggressor),
           -- hidden trades carry no side: infer it from the price against the mid
           CASE WHEN hidden = 0 THEN aggressor ELSE sign(px - mid) END AS dir
    FROM before
)
SELECT s.*, l.mid AS mid_10s,
       2 * dir * (px - s.mid)    / s.mid * 1e4 AS effective_bps,
       2 * dir * (px - l.mid)    / s.mid * 1e4 AS realised_bps,
       2 * dir * (l.mid - s.mid) / s.mid * 1e4 AS impact_bps
FROM signed s ASOF JOIN quotes l
  ON s.symbol = l.symbol AND s.ts + 10000000000 >= l.ts;

-- Dollar-weighted. effective = realised + impact, by construction.
CREATE OR REPLACE TABLE m_costs AS
SELECT symbol,
       sum(effective_bps * shares * px) / sum(shares * px) AS effective_bps,
       sum(realised_bps  * shares * px) / sum(shares * px) AS realised_bps,
       sum(impact_bps    * shares * px) / sum(shares * px) AS impact_bps,
       count(*)                                            AS trades
FROM trade_costs
WHERE hidden = 0
GROUP BY symbol;
