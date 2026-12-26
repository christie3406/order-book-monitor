-- Trading-session helpers. Times are nanoseconds since midnight, New York.
-- Quote prices are in cents; trade prices in 1/10,000 USD.
CREATE OR REPLACE MACRO open_ns()  AS 34200000000000;
CREATE OR REPLACE MACRO close_ns() AS 57600000000000;

-- One row per quote state, with how long it lasted inside the session.
CREATE OR REPLACE TABLE quotes AS
WITH q AS (
    SELECT *, lead(ts, 1, close_ns()) OVER (PARTITION BY symbol ORDER BY ts) AS next_ts
    FROM bbo
)
SELECT symbol,
       greatest(ts, open_ns())                                         AS ts,
       (least(next_ts, close_ns()) - greatest(ts, open_ns())) / 1e9    AS secs,
       bid, bid_sz, ask, ask_sz,
       (bid + ask) / 2.0                                               AS mid,
       ask - bid                                                       AS spread,
       (bid_sz - ask_sz) / (bid_sz + ask_sz)::DOUBLE                   AS imbalance
FROM q
WHERE next_ts > open_ns() AND ts < close_ns()
  AND bid > 0 AND ask < 2000000 AND ask > bid;
