"""What a request did that the database cannot undo.

Whatever changes something outside the database, such as the file storage, calls `outside.changed(what)` first. A request that
did so is never run a second time by itself (`api.core.Guard`).
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

#: One list for a request and for the threads it runs in.
_list: ContextVar[list[str] | None] = ContextVar("correl8_outside", default=None)


@contextmanager
def watching() -> Iterator[list[str]]:
    seen: list[str] = []
    token = _list.set(seen)
    try:
        yield seen
    finally:
        _list.reset(token)


def changed(what: str) -> None:
    seen = _list.get()
    if seen is not None:
        seen.append(what)
