"""Polite async HTTP: per-bucket rate and concurrency limits, bounded retries, and a cache.

Upstream limits (checked 2026-12, see docs/upstream-limits.md):
- NCBI E-utilities: 3 req/s per IP without a key, 10 req/s with `api_key`.
- Crossref (since 2025-12): single-DOI lookups 10/s, queries and filters 3/s, concurrency 3
  in the polite pool (requests carrying a `mailto`); 5/s, 1/s and concurrency 1 otherwise.
- Europe PMC: 10 req/s per IP.
Every user of a public deployment shares these, so the limits live here, not in callers.
Spacing request *starts* is not enough: slow Crossref queries overlap and trip its
concurrency limit, so each bucket also has a semaphore.
"""

from __future__ import annotations

import asyncio
import contextlib
import email.utils
import hashlib
import json
import logging
import os
import random
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger("refsentinel.http")

MAX_ATTEMPTS = 3
MAX_BACKOFF = 30.0
RETRY_STATUS = {429, 500, 502, 503, 504}
NEGATIVE_TTL = 86400.0  # remember a 404 for a day
_NOT_FOUND = {"__refsentinel_404__": True}
_SECRET_PARAMS = {"api_key", "mailto", "email"}


@dataclass(frozen=True)
class Bucket:
    rate: float  # requests per second
    concurrency: int
    timeout: float = 15.0  # seconds for one network call (queueing is not counted)


def default_buckets(polite: bool, ncbi_key: bool) -> dict[str, Bucket]:
    return {
        "ncbi": Bucket(9.0 if ncbi_key else 2.8, 3),
        "crossref-single": Bucket(9.0, 3) if polite else Bucket(4.5, 1),
        # bibliographic queries regularly take 5-20 s upstream
        "crossref-list": Bucket(2.8, 3, 30.0) if polite else Bucket(0.9, 1, 30.0),
        # Europe PMC title-phrase searches can take 10-30 s
        "ebi": Bucket(8.0, 4, 40.0),
        "openalex": Bucket(5.0, 2),
        "doi": Bucket(5.0, 2),
        "default": Bucket(2.0, 2),
    }


def bucket_for(url: str) -> str:
    u = httpx.URL(url)
    host = u.host
    if host == "eutils.ncbi.nlm.nih.gov":
        return "ncbi"
    if host == "api.crossref.org":
        # /works/{doi} is a single lookup; /works?query... and /works?filter... are lists
        return "crossref-single" if re.match(r"^/works/.+", u.path) else "crossref-list"
    if host == "www.ebi.ac.uk":
        return "ebi"
    if host == "api.openalex.org":
        return "openalex"
    if host == "hdl.handle.net":
        return "doi"
    return "default"


class RateLimiter:
    """Evenly spaced request starts. FIFO, because asyncio.Lock is fair."""

    def __init__(self, per_second: float) -> None:
        self.interval = 1.0 / per_second
        self._lock = asyncio.Lock()
        self._next = 0.0

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + self.interval
        delay = slot - now
        if delay <= 0:
            return
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            # Give the slot back if nobody queued behind us, so cancelled callers
            # (client disconnects, deadlines) do not slow down everyone after them.
            if self._next == slot + self.interval:
                self._next = slot
            raise


def backoff(attempt: int, retry_after: str | None) -> float:
    """Seconds to wait before retry `attempt` (0-based). Honours Retry-After, capped."""
    if retry_after:
        try:
            return min(MAX_BACKOFF, max(0.0, float(retry_after)))
        except ValueError:
            try:
                when = email.utils.parsedate_to_datetime(retry_after)
                return min(MAX_BACKOFF, max(0.0, when.timestamp() - time.time()))
            except (TypeError, ValueError):
                pass
    return random.uniform(0.5, 1.0) * min(MAX_BACKOFF, 2.0**attempt)


class Cache:
    """Exact-match response cache in SQLite. Failures never lose a good response."""

    def __init__(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=0.25)
        with contextlib.suppress(sqlite3.Error):
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, body TEXT, ts REAL)"
        )
        self.db.commit()

    @staticmethod
    def key(url: str, params: dict[str, Any]) -> str:
        clean = {k: v for k, v in sorted(params.items()) if k not in _SECRET_PARAMS}
        return hashlib.sha256(f"{url}?{json.dumps(clean, sort_keys=True)}".encode()).hexdigest()

    def get(self, key: str, ttl: float) -> Any | None:
        try:
            row = self.db.execute("SELECT body, ts FROM responses WHERE key=?", (key,)).fetchone()
        except sqlite3.Error as exc:
            log.warning("cache read failed: %s", exc)
            return None
        if not row:
            return None
        try:
            body = json.loads(row[0])
        except ValueError:  # a corrupt row is a cache miss, not a failed source
            return None
        limit = NEGATIVE_TTL if body == _NOT_FOUND else ttl
        return body if time.time() - row[1] < limit else None

    def put(self, key: str, body: Any) -> None:
        try:
            self.db.execute(
                "INSERT OR REPLACE INTO responses VALUES (?, ?, ?)",
                (key, json.dumps(body), time.time()),
            )
            self.db.commit()
        except sqlite3.Error as exc:
            log.warning("cache write failed: %s", exc)

    def close(self) -> None:
        self.db.close()


class _RedactSecrets(logging.Filter):
    """httpx logs full URLs at INFO, which would include the NCBI api_key."""

    _re = re.compile(r"((?:api_key|mailto|email)=)[^&\s\"']+")

    def _clean(self, value: object) -> object:
        return self._re.sub(r"\1REDACTED", value) if isinstance(value, str) else value

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self._clean(str(record.msg))
        if isinstance(record.args, tuple):
            # numbers stay numbers ("%d" in httpx's format); URLs and the rest are redacted
            record.args = tuple(
                a if isinstance(a, int | float) else self._clean(str(a)) for a in record.args
            )
        return True


_redactor = _RedactSecrets()
for _name in ("httpx", "httpcore"):
    if _redactor not in logging.getLogger(_name).filters:
        logging.getLogger(_name).addFilter(_redactor)


class UpstreamError(RuntimeError):
    """An upstream source could not be reached or kept failing. Message has no secrets."""


def default_body_ok(body: Any) -> bool:
    """Do not cache bodies that report an error inside a 200 response (NCBI does this)."""
    if not isinstance(body, dict):
        return True
    inner = body.get("esearchresult") or body
    return not (isinstance(inner, dict) and ("ERROR" in inner or "error" in inner))


class HttpClient:
    def __init__(
        self,
        cache_path: str | Path | None = None,
        buckets: dict[str, Bucket] | None = None,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.mailto = os.getenv("REFSENTINEL_MAILTO", "").strip()
        from . import __version__  # here, not at import time: the package imports this module

        ua = f"RefSentinel/{__version__} (https://github.com/SunnyKK007/refsentinel"
        ua += f"; mailto:{self.mailto})" if self.mailto else ")"
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=5.0),
            headers={"User-Agent": ua},
            transport=transport,
            follow_redirects=True,
        )
        self.buckets = {
            **default_buckets(bool(self.mailto), bool(os.getenv("NCBI_API_KEY"))),
            **(buckets or {}),
        }
        self._limiters: dict[str, RateLimiter] = {}
        self._sems: dict[str, asyncio.Semaphore] = {}
        self._inflight: dict[str, asyncio.Future[Any]] = {}
        self.requests = 0  # upstream calls made, for tests and benchmarks
        path: str | Path = (
            cache_path
            or os.getenv("REFSENTINEL_CACHE")
            or Path.home() / ".cache/refsentinel/http.db"
        )
        self.cache = Cache(path) if str(path) != ":none:" else None

    def _gate(self, bucket: str) -> tuple[RateLimiter, asyncio.Semaphore, float]:
        b = self.buckets.get(bucket, self.buckets["default"])
        if bucket not in self._limiters:
            self._limiters[bucket] = RateLimiter(b.rate)
            self._sems[bucket] = asyncio.Semaphore(b.concurrency)
        return self._limiters[bucket], self._sems[bucket], b.timeout

    async def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        ttl: float = 7 * 86400,
        body_ok: Callable[[Any], bool] = default_body_ok,
        use_cache: bool = True,
        as_text: bool = False,
    ) -> Any | None:
        """GET and decode JSON. Returns None on 404. Raises UpstreamError on failure.

        Identical concurrent requests share one upstream call. as_text=True returns the body
        as a string instead (for XML endpoints).
        """
        params = dict(params or {})
        key = Cache.key(url, {**params, "_as_text": True} if as_text else params)
        cache = self.cache if use_cache else None
        if cache and (hit := cache.get(key, ttl)) is not None:
            return None if hit == _NOT_FOUND else hit
        shared = self._inflight.get(key)
        if shared is not None:
            return await asyncio.shield(shared)
        fut: asyncio.Future[Any] = asyncio.ensure_future(self._fetch(url, params, as_text))
        self._inflight[key] = fut
        fut.add_done_callback(lambda _: self._inflight.pop(key, None))
        body = await asyncio.shield(fut)
        if cache:
            if body is None:
                cache.put(key, _NOT_FOUND)
            elif body_ok(body):
                cache.put(key, body)
        return body

    async def _fetch(self, url: str, params: dict[str, Any], as_text: bool = False) -> Any | None:
        bucket = bucket_for(url)
        limiter, sem, timeout = self._gate(bucket)
        host = httpx.URL(url).host
        reason = "no attempts"
        for attempt in range(MAX_ATTEMPTS):
            retry_after: str | None = None
            resp: httpx.Response | None = None
            async with sem:
                await limiter.wait()
                self.requests += 1
                try:
                    resp = await self.client.get(
                        url, params=params, timeout=httpx.Timeout(timeout, connect=5.0)
                    )
                except httpx.TransportError as exc:
                    reason = type(exc).__name__
            if resp is not None:
                if resp.status_code == 404:
                    return None
                if resp.status_code in RETRY_STATUS:
                    reason = f"HTTP {resp.status_code}"
                    retry_after = resp.headers.get("Retry-After")
                elif resp.status_code >= 400:
                    raise UpstreamError(f"{host} returned HTTP {resp.status_code}")
                else:
                    if as_text:
                        return resp.text
                    try:
                        return resp.json()
                    except ValueError:
                        reason = "invalid JSON"  # maintenance pages arrive as HTML 200s
            if attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(backoff(attempt, retry_after))
        raise UpstreamError(f"{host} failed after {MAX_ATTEMPTS} attempts ({reason})")

    async def get_text(
        self, url: str, params: dict[str, Any] | None = None, ttl: float = 30 * 86400
    ) -> str | None:
        """GET a text body (XML). Same caching, rate limits and retries as get_json."""
        body = await self.get_json(url, params, ttl=ttl, body_ok=lambda _: True, as_text=True)
        return body if isinstance(body, str) else None

    async def aclose(self) -> None:
        await self.client.aclose()
        if self.cache:
            self.cache.close()
