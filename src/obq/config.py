"""Study settings. The stock list was fixed before any result was computed."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "S120925-v50.txt.gz"
DERIVED = ROOT / "data" / "derived"
SQL = ROOT / "sql"
REPORTS = ROOT / "reports"
TRADE_DATE = "2025-12-09"

# Nasdaq-listed, so the closing auction also happens on this venue.
# First ten: lower-priced names expected to trade at a one-cent spread.
# Last ten: higher-priced names expected to trade at wider spreads.
# (Results group stocks by their *measured* spread, not by this expectation.)
SYMBOLS = [
    "INTC", "CSCO", "CMCSA", "KHC", "CSX", "HBAN", "MDLZ", "PYPL", "SBUX", "GILD",
    "AAPL", "MSFT", "NVDA", "AMZN", "AMD", "TSLA", "META", "COST", "AMGN", "ADBE",
]

SEC = 1_000_000_000
OPEN_NS = int(9.5 * 3600) * SEC
CLOSE_NS = 16 * 3600 * SEC

# Passive-order study
ORDER_NOTIONAL = 5_000      # USD: small enough to assume no market impact
SAMPLE_EVERY_S = 15
HORIZON_S = 60
SHORT_HORIZON_S = 10
WARMUP_S = 300              # skip the first five minutes after the open
SEED = 20251209
