-- Where Nasdaq volume trades: displayed book, hidden orders, auctions.
CREATE OR REPLACE TABLE m_volume AS
WITH cont AS (
    SELECT symbol,
           sum(shares) FILTER (WHERE hidden = 0) AS displayed,
           sum(shares) FILTER (WHERE hidden = 1) AS hidden
    FROM trades WHERE ts > open_ns() AND ts < close_ns() GROUP BY symbol
), auction AS (
    SELECT symbol,
           sum(shares) FILTER (WHERE cross_type = 'O') AS opening,
           sum(shares) FILTER (WHERE cross_type = 'C') AS closing
    FROM crosses GROUP BY symbol
), mid AS (
    -- continuous volume priced exactly at the midpoint of Nasdaq's own quote
    SELECT symbol, sum(shares) FILTER (WHERE hidden = 1 AND dir = 0) AS at_mid
    FROM trade_costs GROUP BY symbol
)
SELECT symbol, displayed, hidden, opening, closing,
       displayed + hidden + opening + closing                      AS total,
       hidden  / (displayed + hidden)                              AS hidden_share,
       at_mid  / (displayed + hidden)                              AS mid_share,
       opening / (displayed + hidden + opening + closing)          AS opening_share,
       closing / (displayed + hidden + opening + closing)          AS closing_share
FROM cont JOIN auction USING (symbol) JOIN mid USING (symbol);
