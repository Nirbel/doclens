"""Run a function in a separate process with a timeout.

pdfium is not thread-safe, and a malformed PDF can crash or hang it. Running it in a child
process means a crash or timeout costs one request, not the server. The child is started with
"spawn" so it never inherits the parent's threads or event loop.

`func` and its arguments must be importable and picklable (a module-level function).
"""

import asyncio
import multiprocessing as mp
import pickle
import queue
from collections.abc import Callable
from typing import Any


class IsolatedTimeout(TimeoutError):
    """The child did not finish in time and was killed."""


class IsolatedCrash(RuntimeError):
    """The child died without returning anything."""


def _child(results: Any, func: Callable[..., Any], args: tuple[Any, ...]) -> None:
    try:
        payload = ("ok", func(*args))
    except Exception as error:
        payload = ("error", error)
    try:
        results.put(pickle.dumps(payload))
    except Exception:  # the result or error could not be pickled
        results.put(pickle.dumps(("error", RuntimeError(f"unpicklable result from {func}"))))


def run_isolated(func: Callable[..., Any], *args: Any, timeout: float) -> Any:
    """Blocking call: run `func(*args)` in a child process and return or raise its outcome."""
    context = mp.get_context("spawn")
    results: Any = context.Queue(maxsize=1)
    process = context.Process(target=_child, args=(results, func, args), daemon=True)
    process.start()
    try:
        # Read before join: a large result blocks the child until the parent has drained it.
        # Unpickling is safe here: the bytes come from our own child over a private queue.
        kind, value = pickle.loads(results.get(timeout=timeout))  # noqa: S301
    except queue.Empty:
        process.terminate()
        process.join()
        if process.exitcode not in (None, 0, -15):
            raise IsolatedCrash(f"child exited with code {process.exitcode}") from None
        raise IsolatedTimeout(f"{getattr(func, '__name__', func)} exceeded {timeout}s") from None
    finally:
        process.join(timeout=5)
        if process.is_alive():
            process.kill()
    if kind == "error":
        raise value
    return value


async def run_isolated_async(func: Callable[..., Any], *args: Any, timeout: float) -> Any:
    return await asyncio.to_thread(run_isolated, func, *args, timeout=timeout)
