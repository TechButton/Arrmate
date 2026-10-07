"""Session token management via signed cookies."""

import os

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from fastapi.responses import Response

SESSION_COOKIE = "arrmate_session"
SESSION_MAX_AGE = 86400  # 24 hours

# Allow operators to explicitly override the secure flag via env var.
# Default: True (secure). Set COOKIE_SECURE=false for HTTP-only deployments.
_env = os.environ.get("COOKIE_SECURE", "true").lower()
_COOKIE_SECURE: bool = _env not in ("0", "false", "no")


def create_session_token(
    user_id: str,
    username: str,
    role: str,
    secret_key: str,
    session_version: int = 0,
) -> str:
    """Create a signed session token.

    ``username``/``role`` are informational only: every request re-loads the
    user from the database (see ``dependencies.get_current_user``) and the
    token is only accepted while ``session_version`` matches the user's row.
    """
    s = URLSafeTimedSerializer(secret_key)
    return s.dumps({
        "user_id": user_id,
        "username": username,
        "role": role,
        "sv": int(session_version or 0),
    })


def validate_session_token(token: str, secret_key: str) -> dict | None:
    """Check the signature and age of a session token.

    Returns the decoded payload ({user_id, username, role, sv}) or None.
    Legacy single-user tokens ({"user": ...}) are no longer accepted.
    """
    s = URLSafeTimedSerializer(secret_key)
    try:
        data = s.loads(token, max_age=SESSION_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict) or not data.get("user_id") or data["user_id"] == "legacy":
        return None
    if "username" not in data or "role" not in data:
        return None
    try:
        data["sv"] = int(data.get("sv", 0))
    except (TypeError, ValueError):
        return None
    return data


def set_session_cookie(response: Response, token: str) -> None:
    """Set the session cookie on a response."""
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=_COOKIE_SECURE,
    )


def clear_session_cookie(response: Response) -> None:
    """Delete the session cookie."""
    response.delete_cookie(SESSION_COOKIE, samesite="lax")
