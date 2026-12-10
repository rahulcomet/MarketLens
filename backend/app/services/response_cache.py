"""Reuse successful provider results and coalesce identical requests in flight."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from time import monotonic
from typing import Generic, TypeVar

_Key = TypeVar("_Key", bound=Hashable)
_Value = TypeVar("_Value")


class ResponseCache(Generic[_Key, _Value]):
    def __init__(self, ttl: int = 600, size: int = 128) -> None:
        self._ttl = ttl
        self._size = size
        self._items: OrderedDict[_Key, tuple[float, _Value]] = OrderedDict()
        self._pending: dict[_Key, asyncio.Task[_Value]] = {}

    def get(self, key: _Key) -> _Value | None:
        entry = self._items.get(key)
        if entry is None:
            return None
        expires, value = entry
        if expires <= monotonic():
            self._items.pop(key)
            return None
        self._items.move_to_end(key)
        return value

    async def get_or_load(self, key: _Key, load: Callable[[], Awaitable[_Value]]) -> _Value:
        value = self.get(key)
        if value is not None:
            return value
        pending = self._pending.get(key)
        if pending is None:
            pending = asyncio.create_task(self._load(key, load))
            self._pending[key] = pending
        return await asyncio.shield(pending)

    async def _load(self, key: _Key, load: Callable[[], Awaitable[_Value]]) -> _Value:
        try:
            value = await load()
            self._items[key] = (monotonic() + self._ttl, value)
            if len(self._items) > self._size:
                self._items.popitem(last=False)
            return value
        finally:
            self._pending.pop(key, None)
