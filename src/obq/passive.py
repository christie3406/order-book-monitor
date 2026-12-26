"""When and on which side the hypothetical passive orders are placed."""
from __future__ import annotations

import numpy as np

from .config import CLOSE_NS, HORIZON_S, OPEN_NS, SAMPLE_EVERY_S, SEC, SEED, WARMUP_S


def schedule(symbol_index: int) -> tuple[np.ndarray, np.ndarray]:
    """One buy and one sell order at the same random moment in every 15-second slot.

    Random offsets avoid lining up with activity that clusters on round seconds.
    Every order's full horizon ends before the close.
    """
    rng = np.random.default_rng([SEED, symbol_index])
    first = OPEN_NS + WARMUP_S * SEC
    last = CLOSE_NS - (HORIZON_S + SAMPLE_EVERY_S) * SEC
    slots = np.arange(first, last, SAMPLE_EVERY_S * SEC, dtype=np.int64)
    ts = slots + rng.integers(0, SAMPLE_EVERY_S * SEC, len(slots))
    return np.repeat(ts, 2), np.tile(np.array([1, -1], np.int8), len(ts))
