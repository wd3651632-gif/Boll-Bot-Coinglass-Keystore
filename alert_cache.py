"""
Per-symbol cooldown cache.

After alerting symbol X at time T, suppress further alerts for X until
T + COOLDOWN_SECONDS. In-memory only (resets on bot restart, which is fine
for a 1-hour window).
"""

from __future__ import annotations

import time
from threading import Lock

from config import COOLDOWN_SECONDS


class AlertCooldown:
    def __init__(self, cooldown_seconds: int = COOLDOWN_SECONDS) -> None:
        self.cooldown = cooldown_seconds
        # alerted_until[symbol] = unix_timestamp_when_eligible_again
        self._alerted_until: dict[str, float] = {}
        self._lock = Lock()

    def is_in_cooldown(self, symbol: str) -> bool:
        with self._lock:
            return time.time() < self._alerted_until.get(symbol, 0.0)

    def mark_alerted(self, symbol: str) -> None:
        with self._lock:
            self._alerted_until[symbol] = time.time() + self.cooldown

    def cooldown_remaining(self, symbol: str) -> float:
        with self._lock:
            return max(0.0, self._alerted_until.get(symbol, 0.0) - time.time())

    def __len__(self) -> int:
        with self._lock:
            return len(self._alerted_until)
