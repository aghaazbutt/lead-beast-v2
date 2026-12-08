"""Polite HTTP fetcher per Dev Spec §12 adapter rules.

- Per-host rate limit + jittered pacing (never a fixed interval)
- robots.txt respected
- `Retry-After` honored
- Stable User-Agent
- Timeout + tenacity retries with backoff
- Daily per-host request cap
"""

from __future__ import annotations

import asyncio
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from leadbeast.core.clock import now
from leadbeast.core.config import get_settings
from leadbeast.core.errors import SourceBlocked, SourceTimeout
from leadbeast.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class HostState:
    last_request_at: float = 0.0
    requests_today: int = 0
    day_bucket: str = ""
    robots: RobotFileParser | None = None
    circuit_open_until: float = 0.0


class Fetcher:
    """Async httpx wrapper with politeness. One instance per worker process.

    Usage::

        async with Fetcher() as f:
            r = await f.get("https://example.com/about")
    """

    def __init__(
        self,
        *,
        min_interval_s: float = 1.0,
        max_interval_s: float = 3.0,
        timeout_s: float | None = None,
        max_retries: int = 3,
    ) -> None:
        self._settings = get_settings()
        self._min_interval = min_interval_s
        self._max_interval = max_interval_s
        self._timeout = timeout_s or self._settings.default_timeout_seconds
        self._max_retries = max_retries
        self._hosts: dict[str, HostState] = defaultdict(HostState)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> Fetcher:
        self._client = httpx.AsyncClient(
            http2=True,
            timeout=self._timeout,
            headers={"User-Agent": self._settings.user_agent},
            follow_redirects=True,
        )
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def _enforce_politeness(self, host: str) -> None:
        state = self._hosts[host]
        today = now().date().isoformat()
        if state.day_bucket != today:
            state.day_bucket = today
            state.requests_today = 0

        if state.requests_today >= self._settings.daily_request_cap_per_host:
            raise SourceBlocked(f"Daily cap reached for {host}")

        current_ts = now().timestamp()
        if state.circuit_open_until > current_ts:
            raise SourceBlocked(f"Circuit open for {host}")

        # Jittered delay
        delta = current_ts - state.last_request_at
        wait_for = random.uniform(self._min_interval, self._max_interval) - delta
        if wait_for > 0:
            await asyncio.sleep(wait_for)

        state.last_request_at = now().timestamp()
        state.requests_today += 1

    async def _check_robots(self, url: str) -> bool:
        parsed = urlparse(url)
        host = f"{parsed.scheme}://{parsed.netloc}"
        state = self._hosts[parsed.netloc]
        if state.robots is None:
            rp = RobotFileParser()
            rp.set_url(f"{host}/robots.txt")
            try:
                assert self._client is not None
                resp = await self._client.get(f"{host}/robots.txt", timeout=5.0)
                if resp.status_code == 200:
                    rp.parse(resp.text.splitlines())
                else:
                    # No robots.txt means allowed
                    rp.allow_all = True  # type: ignore[attr-defined]
            except Exception:
                rp.allow_all = True  # type: ignore[attr-defined]
            state.robots = rp
        return state.robots.can_fetch(self._settings.user_agent, url)

    async def get(self, url: str, **kwargs: object) -> httpx.Response:
        """Polite GET. Raises SourceBlocked / SourceTimeout on failure."""
        parsed = urlparse(url)
        host = parsed.netloc

        if not await self._check_robots(url):
            raise SourceBlocked(f"robots.txt disallows {url}")

        async with self._locks[host]:
            await self._enforce_politeness(host)

        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(self._max_retries),
                wait=wait_exponential_jitter(initial=1, max=10),
                retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError)),
                reraise=True,
            ):
                with attempt:
                    assert self._client is not None
                    resp = await self._client.get(url, **kwargs)  # type: ignore[arg-type]
                    if resp.status_code in (429, 503):
                        retry_after = resp.headers.get("Retry-After")
                        wait_s = int(retry_after) if retry_after and retry_after.isdigit() else 60
                        self._hosts[host].circuit_open_until = (
                            now() + timedelta(seconds=wait_s)
                        ).timestamp()
                        raise SourceBlocked(f"{url} returned {resp.status_code}")
                    return resp
            raise SourceTimeout(url)
        except httpx.TimeoutException as e:
            raise SourceTimeout(url) from e

    async def post(self, url: str, **kwargs: object) -> httpx.Response:
        parsed = urlparse(url)
        async with self._locks[parsed.netloc]:
            await self._enforce_politeness(parsed.netloc)
        assert self._client is not None
        return await self._client.post(url, **kwargs)  # type: ignore[arg-type]
