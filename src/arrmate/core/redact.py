"""Central redaction of secrets from error messages and log records.

Several services (SABnzbd, LazyLibrarian, TMDB, Last.fm...) take their API key
as a query-string parameter, and httpx puts the full request URL into its
exception messages and its own INFO logs. Anything that may reach a user or a
log file should pass through :func:`redact` (or :func:`safe_error`).
:func:`install_log_redaction` applies it to every log record process-wide.
"""

import logging
import re
import traceback

REDACTED = "[REDACTED]"

# key=value pairs in query strings / form bodies whose value is a credential
_SECRET_PARAM_RE = re.compile(
    r"(?i)(\b(?:apikey|api_key|api-key|x-api-key|x-plex-token|plex_token|token|"
    r"access_token|auth|authtoken|password|passwd|pass|pwd|secret|key|"
    r"ma_password|session)=)[^&\s'\"#<>]+"
)
# credentials embedded in URLs: scheme://user:password@host
_USERINFO_RE = re.compile(r"(?i)(\b[a-z][a-z0-9+.\-]*://)[^/\s:@]+:[^/\s@]+@")
# header-style "X-Api-Key: value", "'X-Plex-Token': 'value'", "Authorization: Bearer x"
_HEADER_RE = re.compile(
    r"(?i)((?:x-api-key|x-plex-token|authorization)['\"]?\s*[:=]\s*['\"]?)"
    r"(?:bearer\s+|basic\s+)?[^\s'\",}]+"
)

_SECRET_SETTING_SUFFIXES = ("_api_key", "_token", "_password", "_webhook_url")
_MIN_LITERAL_LEN = 6


def _configured_secrets() -> list[str]:
    try:
        from ..config.settings import settings
    except Exception:
        return []
    values = []
    for name in type(settings).model_fields:
        if name == "secret_key" or name.endswith(_SECRET_SETTING_SUFFIXES):
            value = getattr(settings, name, None)
            if isinstance(value, str) and len(value) >= _MIN_LITERAL_LEN:
                values.append(value)
    # longest first so a secret containing another is fully replaced
    return sorted(set(values), key=len, reverse=True)


def redact(text: str) -> str:
    """Return *text* with credentials replaced by ``[REDACTED]``."""
    if not text:
        return text
    if not isinstance(text, str):
        text = str(text)
    for secret in _configured_secrets():
        if secret in text:
            text = text.replace(secret, REDACTED)
    text = _SECRET_PARAM_RE.sub(lambda m: m.group(1) + REDACTED, text)
    text = _USERINFO_RE.sub(lambda m: m.group(1) + REDACTED + "@", text)
    text = _HEADER_RE.sub(lambda m: m.group(1) + REDACTED, text)
    return text


def safe_error(exc: BaseException | str) -> str:
    """``str(exc)`` with secrets redacted — use when an error is shown to a user."""
    return redact(str(exc))


# ── Logging ──────────────────────────────────────────────────────────────────

_installed = False


def _redact_arg(arg):
    if arg is None or isinstance(arg, (bool, int, float)):
        return arg
    text = str(arg)
    red = redact(text)
    return arg if red == text else red


def install_log_redaction() -> None:
    """Redact secrets from every log record created in this process (idempotent).

    Messages, %-style arguments (strings, exceptions, httpx.URL objects...) and
    formatted tracebacks are all redacted. Argument tuples keep their shape so
    formatters that unpack ``record.args`` (e.g. uvicorn's access log) still work.
    """
    global _installed
    if _installed:
        return
    original_factory = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = original_factory(*args, **kwargs)
        try:
            if isinstance(record.msg, str):
                record.msg = redact(record.msg)
            if isinstance(record.args, tuple):
                record.args = tuple(_redact_arg(a) for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: _redact_arg(v) for k, v in record.args.items()}
            if record.exc_info and not record.exc_text:
                record.exc_text = redact(
                    "".join(traceback.format_exception(*record.exc_info))
                ).rstrip("\n")
        except Exception:  # never let redaction break logging
            pass
        return record

    logging.setLogRecordFactory(factory)
    _installed = True
