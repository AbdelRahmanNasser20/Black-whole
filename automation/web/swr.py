"""Stale-while-revalidate memo for the slow public reads.

Why (2026-12-11): the database went IO-bound (Supabase Micro, 1 GB RAM, a
3.2 GB database) and the heavy `listing_snapshots` reads took 30-120 s. Each
public memo expired every 5 minutes, and the NEXT visitor ran the reload
inside the request: /platform/api/auctions hit Cloudflare's 524 and
/deals/api/lots gave no answer in 40 s.

Rules:
  · fresh   → the memo.
  · expired → the OLD value at once; one reload starts in a daemon thread.
  · cold    → `cold_wait=None` loads in the caller's thread (as before);
              otherwise one background load starts and the caller waits at
              most `cold_wait` seconds, then gets `Warming`.
  · failure → remembered for `fail_backoff` seconds, so an outage is not
              re-queried per page view; a failure is never memoised as a value.
  · `max_stale` → an entry older than this is never served (it is cold again):
    a reload that keeps failing cannot publish an old set forever.
  · `heavy=True` loads hold one of HEAVY_SLOTS (waiting at most
    HEAVY_ACQUIRE_TIMEOUT), so the slow reads never take every pooled
    connection (pool max 4) away from the fast requests. Heavy loaders call
    `heavy_timeout(conn)` first: a hung read is cancelled by Postgres after
    HEAVY_STATEMENT_TIMEOUT_MS and frees its slot and its connection.

Public, user-independent reads only — never a per-user payload.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Hashable

log = logging.getLogger(__name__)

HEAVY_SLOTS = max(1, int(os.getenv("HEAVY_READ_SLOTS", "2")))
HEAVY = threading.BoundedSemaphore(HEAVY_SLOTS)
HEAVY_ACQUIRE_TIMEOUT = float(os.getenv("HEAVY_READ_ACQUIRE_TIMEOUT", "120"))
HEAVY_STATEMENT_TIMEOUT_MS = int(os.getenv("HEAVY_READ_STATEMENT_TIMEOUT_MS", "90000"))
SHORT_TTL = 30.0          # seconds a partial answer (`Short`) stays memoised


class Warming(RuntimeError):
    """A cold memo is still loading; the caller answers without it."""


class Short:
    """Wrap a loader's value to memoise it for SHORT_TTL only (a partial answer)."""
    __slots__ = ("value",)

    def __init__(self, value: Any):
        self.value = value


@contextmanager
def heavy_slot():
    """Hold one heavy-read slot. Raises when none frees up in time."""
    if not HEAVY.acquire(timeout=HEAVY_ACQUIRE_TIMEOUT):
        raise RuntimeError("no heavy-read slot free")
    try:
        yield
    finally:
        HEAVY.release()


def heavy_timeout(conn) -> None:
    """Cap every statement of this transaction (set_config(..., true) = SET LOCAL)."""
    conn.execute("SELECT set_config('statement_timeout', %s, true)",
                 (f"{HEAVY_STATEMENT_TIMEOUT_MS}ms",))


class Memo:
    def __init__(self, name: str, ttl: float, *, cold_wait: float | None = None,
                 fail_backoff: float = 30.0, heavy: bool = False, max_stale: float | None = None):
        self.name, self.ttl, self.cold_wait = name, float(ttl), cold_wait
        self.max_stale = float(max_stale) if max_stale is not None else None
        self.fail_backoff, self.heavy = float(fail_backoff), heavy
        self._lock = threading.Lock()
        self._data: dict[Hashable, tuple[float, Any, float]] = {}   # key → (at, value, ttl)
        self._fail_until: dict[Hashable, float] = {}
        self._errors: dict[Hashable, BaseException] = {}
        self._running: dict[Hashable, threading.Event] = {}

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._fail_until.clear()
            self._errors.clear()

    def _put(self, key: Hashable, value: Any) -> None:
        ttl = self.ttl
        if isinstance(value, Short):
            value, ttl = value.value, min(self.ttl, SHORT_TTL)
        with self._lock:
            self._data[key] = (time.monotonic(), value, ttl)
            self._fail_until.pop(key, None)
            self._errors.pop(key, None)

    def _load(self, key: Hashable, loader: Callable[[], Any]) -> None:
        try:
            if self.heavy:
                with heavy_slot():
                    value = loader()
            else:
                value = loader()
        except Exception as e:  # noqa: BLE001 - remembered, re-raised to a waiting caller
            log.warning("%s reload failed", self.name, exc_info=True)
            with self._lock:
                self._fail_until[key] = time.monotonic() + self.fail_backoff
                self._errors[key] = e
            return
        self._put(key, value)

    def _spawn(self, key: Hashable, loader: Callable[[], Any]) -> threading.Event:
        """One background load per key. Caller holds `_lock`."""
        ev = self._running.get(key)
        if ev is not None:
            return ev
        ev = self._running[key] = threading.Event()
        self._errors.pop(key, None)

        def run() -> None:
            try:
                self._load(key, loader)
            finally:
                with self._lock:
                    self._running.pop(key, None)
                ev.set()

        threading.Thread(target=run, name=f"swr-{self.name}", daemon=True).start()
        return ev

    def get(self, key: Hashable, loader: Callable[[], Any]) -> Any:
        return self.get_with_age(key, loader)[0]

    def _usable(self, hit, now: float) -> bool:
        return hit is not None and (self.max_stale is None or now - hit[0] < self.max_stale)

    def get_with_age(self, key: Hashable, loader: Callable[[], Any]) -> tuple[Any, float]:
        """(value, age in seconds). Age lets a caller re-check what must be fresher."""
        now = time.monotonic()
        with self._lock:
            hit = self._data.get(key)
            if hit and now - hit[0] < hit[2]:
                return hit[1], now - hit[0]
            backing_off = now < self._fail_until.get(key, 0.0)
            if self._usable(hit, now):
                if not backing_off:
                    self._spawn(key, loader)
                return hit[1], now - hit[0]
            if backing_off:
                raise RuntimeError(f"{self.name} read is backing off") from self._errors.get(key)
            if self.cold_wait is not None:
                ev = self._spawn(key, loader)
        if self.cold_wait is None:
            value = loader()                       # cold, inline: the caller pays once
            self._put(key, value)
            return (value.value if isinstance(value, Short) else value), 0.0
        ev.wait(self.cold_wait)
        with self._lock:
            hit = self._data.get(key)
            if hit is not None and hit[0] >= now:      # loaded while this caller waited
                return hit[1], time.monotonic() - hit[0]
            err = self._errors.get(key)
        if err is not None:
            raise RuntimeError(f"{self.name} read failed") from err
        raise Warming(f"{self.name} is loading")
