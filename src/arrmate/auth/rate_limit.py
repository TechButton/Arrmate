"""Simple in-memory fixed-window rate limiter for login endpoints.

No external dependencies — keeps track of (count, window_start) per key.
Not persisted across restarts, which is acceptable for brute-force throttling.

Client IPs come from the socket peer. ``X-Forwarded-For`` is honoured only
when the peer is listed in ``TRUSTED_PROXIES``; the client is then the
right-most address in the chain that is not itself a trusted proxy.
"""

import asyncio
import ipaddress
import logging
import time
from collections import defaultdict
from typing import Iterable, Tuple

logger = logging.getLogger(__name__)

_Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class RateLimiter:
    """Fixed-window rate limiter keyed on an arbitrary string (e.g. client IP).

    Args:
        max_calls: Maximum number of calls allowed in *window_seconds*.
        window_seconds: Length of the counting window in seconds.
    """

    def __init__(self, max_calls: int = 10, window_seconds: int = 60) -> None:
        self.max_calls = max_calls
        self.window_seconds = window_seconds
        # key → [count, window_start_time]
        self._counters: dict = defaultdict(lambda: [0, 0.0])
        self._lock = asyncio.Lock()

    async def check(self, key: str) -> Tuple[bool, int]:
        """Count one call for *key* and report whether it is within the limit.

        Returns:
            (allowed, retry_after_seconds)
            allowed is True when the call should proceed.
            retry_after_seconds is 0 when allowed, otherwise seconds until reset.
        """
        now = time.monotonic()
        async with self._lock:
            count, window_start = self._counters[key]
            if now - window_start >= self.window_seconds:
                # New window
                self._counters[key] = [1, now]
                return True, 0
            if count < self.max_calls:
                self._counters[key][0] += 1
                return True, 0
            retry_after = int(self.window_seconds - (now - window_start)) + 1
            return False, retry_after

    async def is_blocked(self, key: str) -> Tuple[bool, int]:
        """Report whether *key* is over the limit WITHOUT counting a call."""
        now = time.monotonic()
        async with self._lock:
            if key not in self._counters:
                return False, 0
            count, window_start = self._counters[key]
            if now - window_start >= self.window_seconds or count < self.max_calls:
                return False, 0
            return True, int(self.window_seconds - (now - window_start)) + 1

    async def hit(self, key: str) -> None:
        """Count one event (e.g. a failed login) for *key*."""
        await self.check(key)

    async def reset(self, key: str) -> None:
        """Forget *key* (e.g. after a successful login)."""
        async with self._lock:
            self._counters.pop(key, None)

    def _get_client_ip(self, request) -> str:
        """Backwards-compatible wrapper around :func:`get_client_ip`."""
        return get_client_ip(request)


def _parse_networks(entries: Iterable[str]) -> list[_Network]:
    networks: list[_Network] = []
    for entry in entries:
        entry = (entry or "").strip()
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            logger.warning("Ignoring invalid TRUSTED_PROXIES entry: %r", entry)
    return networks


def _is_trusted(addr: str, networks: list[_Network]) -> bool:
    try:
        ip = ipaddress.ip_address(addr.strip())
    except ValueError:
        return False
    return any(ip in net for net in networks)


def get_client_ip(request, trusted_proxies: Iterable[str] | None = None) -> str:
    """Return the client IP for rate limiting.

    The socket peer address is used unless it is a trusted proxy, in which case
    the ``X-Forwarded-For`` chain is walked from the right and the first
    address that is not a trusted proxy is returned. Client-supplied
    left-most values can therefore never select the rate-limit bucket.
    """
    if trusted_proxies is None:
        from ..config.settings import settings
        trusted_proxies = settings.trusted_proxies

    peer = request.client.host if request.client else "unknown"
    networks = _parse_networks(trusted_proxies)
    if not networks or not _is_trusted(peer, networks):
        return peer

    forwarded_for = request.headers.get("X-Forwarded-For", "")
    hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
    for hop in reversed(hops):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            # Garbage in the chain: stop trusting it and fall back to the peer.
            return peer
        if not _is_trusted(hop, networks):
            return hop
    # Every hop is a trusted proxy (or there was no header): use the left-most.
    return hops[0] if hops else peer


def username_key(username: str) -> str:
    """Normalised per-account rate-limit key."""
    return "user:" + (username or "").strip().lower()


# Shared limiter instances
# 10 attempts per client IP per 60 seconds (all login endpoints share this quota)
login_limiter = RateLimiter(max_calls=10, window_seconds=60)
# 10 FAILED attempts per username per 15 minutes, regardless of source IP
login_user_limiter = RateLimiter(max_calls=10, window_seconds=900)
