-- Quoted spread and displayed size, weighted by how long each quote stood.
CREATE OR REPLACE TABLE m_quoted AS
SELECT symbol,
       sum(mid * secs) / sum(secs) / 100                         AS avg_price,
       sum(spread * secs) / sum(secs)                            AS spread_ticks,
       sum(spread / mid * 1e4 * secs) / sum(secs)                AS spread_bps,
       sum(secs) FILTER (WHERE spread = 1) / sum(secs)           AS share_at_one_tick,
       sum((bid_sz + ask_sz) / 2 * mid / 100 * secs) / sum(secs) AS touch_usd,
       sum(secs)                                                 AS secs_covered
FROM quotes
GROUP BY symbol;

-- "One-tick" stocks: the one-cent minimum price step is what limits the spread.
CREATE OR REPLACE TABLE stock_group AS
SELECT symbol,
       CASE WHEN spread_ticks < 1.5 THEN 'one-tick' ELSE 'wider' END AS grp
FROM m_quoted;

CREATE OR REPLACE TABLE m_depth AS
SELECT d.symbol,
       avg((d.bid5 + d.ask5) / 2.0 * q.avg_price) AS depth5_usd
FROM depth d JOIN m_quoted q USING (symbol)
GROUP BY d.symbol;
