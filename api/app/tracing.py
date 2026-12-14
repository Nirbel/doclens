"""Tracing that never leaks a user's document text and never blocks a request.

Every stage of a turn is wrapped in `tracer.span(...)`. What happens to the finished span
depends on the subclass: nothing (`NoopTracer`, used when tracing is off), kept in memory
(`MemoryTracer`, used in tests), or sent to Langfuse (not built yet: it needs keys and a
look at the current ingestion API).

Privacy is enforced here, not left to callers. Attributes that carry text (a question, an
answer, a passage) are dropped unless the document is one of the public samples and
`content_mode` allows it. Ids, counts, scores and timings always pass.
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

TEXT_KEYS = frozenset({"input", "output", "question", "answer", "text", "quote", "passages"})
ContentMode = Literal["public_only", "never"]


def scrub(attrs: dict[str, Any], *, public: bool, mode: ContentMode) -> dict[str, Any]:
    allow_text = public and mode == "public_only"
    return {key: value for key, value in attrs.items() if allow_text or key not in TEXT_KEYS}


class Span:
    def __init__(self, attrs: dict[str, Any], public: bool, mode: ContentMode) -> None:
        self._public = public
        self._mode = mode
        self.attrs = scrub(attrs, public=public, mode=mode)

    def set(self, **attrs: Any) -> None:
        self.attrs.update(scrub(attrs, public=self._public, mode=self._mode))


class Tracer:
    def __init__(self, content_mode: ContentMode = "public_only") -> None:
        self._mode = content_mode

    @contextmanager
    def span(self, name: str, *, public: bool, **attrs: Any) -> Iterator[Span]:
        span = Span(attrs, public, self._mode)
        started = time.perf_counter()
        try:
            yield span
        except Exception as error:
            span.attrs["error"] = type(error).__name__
            raise
        finally:
            self._emit({"name": name, "seconds": time.perf_counter() - started, **span.attrs})

    def _emit(self, event: dict[str, Any]) -> None:
        """Hook for subclasses. Must be quick and must not raise."""


class NoopTracer(Tracer):
    pass


class MemoryTracer(Tracer):
    def __init__(self, content_mode: ContentMode = "public_only") -> None:
        super().__init__(content_mode)
        self.events: list[dict[str, Any]] = []

    def _emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)
