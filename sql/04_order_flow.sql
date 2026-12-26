-- How displayed orders entered during the session ended.
-- A replaced order counts as ended, and its replacement as a new order.
CREATE OR REPLACE TABLE m_orders AS
SELECT symbol,
       count(*)                                                       AS orders,
       avg((executed > 0)::INT)                                       AS share_any_fill,
       sum(executed) / sum(shares)                                    AS share_volume_filled,
       avg((executed = 0 AND "end" IN (68, 85, 88))::INT)             AS share_cancelled_unfilled,
       avg(("end" IN (68, 85, 88) AND executed = 0
            AND ts_end - ts_add < 100000000)::INT)                    AS share_cancelled_100ms,
       median((ts_end - ts_add) / 1e9)
           FILTER (WHERE executed = 0 AND "end" IN (68, 85, 88))      AS median_life_cancelled_s,
       count(*) / nullif(sum((executed > 0)::INT), 0)                 AS orders_per_filled_order
FROM orders
WHERE ts_add > open_ns() AND ts_add < close_ns()
GROUP BY symbol;

-- Does distance from the best price at entry change how an order ends?
CREATE OR REPLACE TABLE m_orders_by_distance AS
SELECT g.grp,
       CASE WHEN dist < 0 THEN 0 WHEN dist = 0 THEN 1 WHEN dist = 1 THEN 2
            WHEN dist <= 5 THEN 3 ELSE 4 END                          AS bucket,
       symbol,
       count(*)                                                       AS orders,
       avg((executed > 0)::INT)                                       AS share_any_fill
FROM orders JOIN stock_group g USING (symbol)
WHERE ts_add > open_ns() AND ts_add < close_ns()
GROUP BY ALL;
