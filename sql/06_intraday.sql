-- Quarter-hour profiles, each stock relative to its own daily average so that
-- large stocks do not dominate the picture.
CREATE OR REPLACE TABLE m_intraday AS
WITH q AS (
    SELECT symbol, (ts // 900000000000)::INT AS bucket,
           sum(spread / mid * 1e4 * secs) / sum(secs)               AS spread_bps,
           sum((bid_sz + ask_sz) / 2 * mid / 100 * secs) / sum(secs) AS touch_usd
    FROM quotes GROUP BY ALL
), t AS (
    SELECT symbol, (ts // 900000000000)::INT AS bucket, sum(shares) AS volume
    FROM trades WHERE ts > open_ns() AND ts < close_ns() GROUP BY ALL
)
SELECT symbol, bucket, bucket / 4.0 AS hour,
       spread_bps / avg(spread_bps) OVER w AS spread_rel,
       touch_usd  / avg(touch_usd)  OVER w AS touch_rel,
       volume     / avg(volume)     OVER w AS volume_rel
FROM q JOIN t USING (symbol, bucket)
WINDOW w AS (PARTITION BY symbol);
