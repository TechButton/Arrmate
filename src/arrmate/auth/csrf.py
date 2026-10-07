"""CSRF protection for the cookie-authenticated web UI (Origin check).

Session cookies are already SameSite=Lax; this adds an explicit server-side
check so that state-changing requests (POST/PUT/PATCH/DELETE to /web/*) are
only accepted from Arrmate's own origin:

- If the request has an ``Origin`` header (or, failing that, a ``Referer``),
  its host must be one of: the request ``Host``, ``X-Forwarded-Host``,
  ``ARRMATE_BASE_URL``'s host, or an entry of ``CSRF_TRUSTED_ORIGINS``.
- ``Origin: null`` is rejected.
- With neither header, ``Sec-Fetch-Site: cross-site`` is rejected; otherwise
  the request is allowed (non-browser clients do not carry ambient cookies
  from another site).

Trusting ``Host``/``X-Forwarded-Host`` here is safe: a cross-site attacker can
make the victim's browser send a request, but cannot set those headers.
"""

from urllib.parse import urlsplit

_DEFAULT_PORTS = {"http": "80", "https": "443"}


def _normalise(netloc: str, scheme: str = "") -> str:
    netloc = (netloc or "").strip().lower().rstrip(".")
    if ":" in netloc and not netloc.endswith("]"):
        host, _, port = netloc.rpartition(":")
        if port in _DEFAULT_PORTS.values() and (not scheme or _DEFAULT_PORTS.get(scheme) == port):
            return host
    return netloc


def _origin_netloc(value: str) -> str | None:
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return _normalise(parts.netloc, parts.scheme)


def allowed_netlocs(request) -> set[str]:
    from ..config.settings import settings

    allowed: set[str] = set()
    host = request.headers.get("host")
    if host:
        allowed.add(_normalise(host))
    for fwd in (request.headers.get("x-forwarded-host") or "").split(","):
        if fwd.strip():
            allowed.add(_normalise(fwd))
    for value in [settings.arrmate_base_url or "", *settings.csrf_trusted_origins]:
        if value:
            netloc = _origin_netloc(value if "://" in value else f"https://{value}")
            if netloc:
                allowed.add(netloc)
    return allowed


def origin_allowed(request) -> bool:
    """True if a state-changing request may proceed (see module docstring)."""
    origin = request.headers.get("origin")
    if origin is None:
        referer = request.headers.get("referer")
        if referer:
            origin = referer
        else:
            return request.headers.get("sec-fetch-site", "").lower() != "cross-site"
    if origin.strip().lower() == "null":
        return False
    netloc = _origin_netloc(origin)
    if not netloc:
        return False
    return netloc in allowed_netlocs(request)
