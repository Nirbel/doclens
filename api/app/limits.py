"""Protection against running out of quota or being flooded.

The embedding quota is free and small, so `TokenBudget` caps the tokens that uploads may spend
per day and survives restarts, because an in-memory counter would reset on every reload.
Questions are never refused: embedding one costs a few dozen tokens.
"""

import json
import os
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path


class BudgetExceeded(Exception):
    """Uploading is paused for today to stay inside the embedding quota."""


def utc_today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class TokenBudget:
    def __init__(self, path: Path, cap: int, today: Callable[[], str] = utc_today) -> None:
        self._path = path
        self._cap = cap
        self._today = today
        self._date, self._used = self._load()

    def _load(self) -> tuple[str, int]:
        try:
            data = json.loads(self._path.read_text())
            return str(data["date"]), int(data["used"])
        except (OSError, ValueError, KeyError):
            return self._today(), 0

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"date": self._date, "used": self._used}))
        os.replace(temporary, self._path)  # atomic, so a crash never leaves a half-written file

    def _roll_over(self) -> None:
        if self._date != self._today():
            self._date, self._used = self._today(), 0

    def charge_ingest(self, tokens: int) -> None:
        """Reserve tokens for an upload, or refuse if that would pass the daily cap."""
        self._roll_over()
        if self._used + tokens > self._cap:
            raise BudgetExceeded("Uploads are paused for today; sample documents still work.")
        self._used += tokens
        self._save()

    def record_query(self, tokens: int) -> None:
        """Count a question's cost. Never refuses."""
        self._roll_over()
        self._used += tokens
        self._save()

    @property
    def used(self) -> int:
        self._roll_over()
        return self._used

    @property
    def cap(self) -> int:
        return self._cap


class GuestQuota:
    """Questions guests may ask per UTC day: a few per visitor, and a ceiling for all together.

    The total is saved to disk, so a restart cannot reset it. The per-visitor counts stay in
    memory, so no visitor's address is ever stored.
    """

    def __init__(
        self, path: Path, per_visitor: int, total: int, today: Callable[[], str] = utc_today
    ) -> None:
        self._total = TokenBudget(path, total, today)  # a saved daily counter, here of questions
        self._per_visitor = per_visitor
        self._today = today
        self._date = today()
        self._asked: Counter[str] = Counter()

    def take(self, visitor: str) -> bool:
        """True if this visitor may ask one more question today, which is then counted."""
        if self._date != self._today():
            self._date, self._asked = self._today(), Counter()
        if self._asked[visitor] >= self._per_visitor:
            return False
        try:
            self._total.charge_ingest(1)
        except BudgetExceeded:
            return False
        self._asked[visitor] += 1
        return True


class RateLimiter:
    """Token bucket per key (an IP or a workspace). In memory, so one process only.

    shortcut: counters live in this process; a second worker would double the allowance.
    Move them to Redis if the API ever runs with more than one worker.
    """

    def __init__(
        self, per_minute: float, burst: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._rate = per_minute / 60.0
        self._burst = float(burst)
        self._clock = clock
        self._tokens: dict[str, float] = defaultdict(lambda: float(burst))
        self._seen: dict[str, float] = {}

    def retry_after(self, key: str) -> float:
        """0.0 if the request may proceed (and is counted), else seconds to wait."""
        now = self._clock()
        elapsed = now - self._seen.get(key, now)
        self._seen[key] = now
        tokens = min(self._burst, self._tokens[key] + elapsed * self._rate)
        if tokens >= 1.0:
            self._tokens[key] = tokens - 1.0
            return 0.0
        self._tokens[key] = tokens
        return (1.0 - tokens) / self._rate


class ReplayCache:
    """Remembers the events of recent answers, so a retried request is not answered twice.

    A client that loses its connection mid-answer resends the same `message_id`; replaying the
    stored events costs no model call. In memory and bounded, so one process only.
    """

    def __init__(self, size: int = 200) -> None:
        self._size = size
        self._items: dict[str, list[tuple[str, dict[str, object]]]] = {}

    def get(self, key: str) -> list[tuple[str, dict[str, object]]] | None:
        return self._items.get(key)

    def put(self, key: str, events: list[tuple[str, dict[str, object]]]) -> None:
        self._items[key] = events
        while len(self._items) > self._size:
            del self._items[next(iter(self._items))]  # dicts keep insertion order: drop the oldest
