# Order book quality monitor and passive-order study

Rebuilds full-depth order books from a day of raw Nasdaq TotalView-ITCH 5.0 messages, computes market
quality metrics in SQL, and asks: **when is it better to wait with a passive order than to cross the spread?**

- [Research note (PDF)](reports/research_note.pdf)
- [Order book quality monitor (HTML)](reports/monitor.html): download and open in a browser

![Fill rate and saving by order book imbalance](reports/figures/passive_obi.svg)

**Main result (20 stocks, 9 December 2025, before fees).** At a one-tick spread, waiting beats crossing when
the trader's own side of the book is thin and loses when it is crowded. With wider spreads, waiting is cheaper
on average in every state. Fees can weaken the case for crossing. One day of US data shows the method, not a
general result.

## How it works

| Stage | Command | Code |
|---|---|---|
| Decode 590 million messages, keep 20 stocks | `obq extract` | `src/obq/itch.py` |
| Rebuild books, follow simulated orders in the queue | `obq books` | `src/obq/book.py`, `passive.py` |
| Load DuckDB, compute metrics | `obq load` | `sql/01`–`07` |
| Statistics, charts, documents | `obq report` | `src/obq/study.py`, `charts.py`, `report.py` |

## Run it

Needs Python 3.11+, about 10 GB of disk and 6 GB of free memory. The full run takes a few minutes.

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
mkdir -p data/raw
curl -o data/raw/S120925-v50.txt.gz "https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/S120925-v50.txt.gz"   # 7.9 GB
.venv/bin/obq all
.venv/bin/pytest
```

Raw and derived message data are not included in this repository.

## Checks

- Hand-calculated tests for the order book, queue tracking, fill rules and SQL metrics.
- `tests/reference.py` is a second, deliberately simple order book. It must agree with the fast one on random
  message sequences.
- Every run stops if a message refers to an unknown order or a size turns negative. On this day: none did,
  and no book was locked or crossed during trading.

## Design choices worth knowing

- **Type C executions.** Some orders trade at a better price than they display. These trades do not count as
  fills for a simulated order waiting at the displayed price.
- **Imbalance** is measured from the trader's side: positive means the trader's own side is the thin one.
- **Intervals** resample stocks and 15-minute blocks, not single orders.

See the research note for limits.
