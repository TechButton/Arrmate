"""Persistence layer for service settings (saved to /data/services.json).

Settings priority:
  1. Environment variables (set at container launch, always win at startup)
  2. /data/services.json (written by the Settings UI, applied at startup for
     fields that env vars left empty)
  3. Pydantic field defaults

When the UI saves a value it is applied to the running settings object immediately
(no restart needed) AND written to services.json so it survives restarts.
"""

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Bumped when the meaning of saved values changes.
#   2 (v2.3.0): plex_sso_require_approval defaults to on; older files saved the
#      unchecked box as False simply because that was the old default.
CONFIG_VERSION = 2

# Checkbox fields — checked sends "on", unchecked is absent from the form.
_BOOL_FIELDS = {"plex_sso_enabled", "plex_sso_require_approval", "plex_sso_verify_plex_friends"}
# A form that renders the boolean checkboxes always includes this field too, so
# its presence tells us that absent checkboxes really mean "unchecked".
_BOOL_FORM_MARKER = "plex_sso_default_role"

# Every field that can be edited through the Settings UI
CONFIGURABLE_FIELDS: set[str] = {
    # LLM
    "llm_provider",
    "ollama_base_url",
    "ollama_model",
    "openai_api_key",
    "openai_model",
    "openai_base_url",
    "anthropic_api_key",
    "anthropic_model",
    # Media services
    "sonarr_url", "sonarr_api_key",
    "radarr_url", "radarr_api_key",
    "lidarr_url", "lidarr_api_key",
    "bazarr_url", "bazarr_api_key",
    "plex_url", "plex_token",
    "audiobookshelf_url", "audiobookshelf_api_key",
    "lazylibrarian_url", "lazylibrarian_api_key",
    "readmeabook_url", "readmeabook_api_key",
    # External APIs
    "tmdb_api_key",
    # Download clients
    "sabnzbd_url", "sabnzbd_api_key",
    "nzbget_url", "nzbget_username", "nzbget_password",
    "qbittorrent_url", "qbittorrent_username", "qbittorrent_password",
    "transmission_url", "transmission_username", "transmission_password",
    # Notification webhooks
    "slack_webhook_url",
    "discord_webhook_url",
    # General
    "arrmate_base_url",
    # Plex SSO
    "plex_sso_enabled",
    "plex_sso_default_role",
    "plex_sso_require_approval",
    "plex_sso_verify_plex_friends",
}


def _config_path() -> Path:
    from .settings import settings
    return Path(settings.auth_data_dir) / "services.json"


def _load_json() -> dict:
    path = _config_path()
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception as e:
            logger.warning(f"Could not read services.json: {e}")
    return {}


def apply_saved_config() -> None:
    """Apply services.json to settings for fields that env vars left empty.

    Call once at startup, after Pydantic has already loaded env vars.
    """
    from .settings import settings

    saved = _load_json()
    version = saved.get("_config_version", 1)
    for key, value in saved.items():
        if key not in CONFIGURABLE_FIELDS or not hasattr(settings, key):
            continue
        if key in _BOOL_FIELDS:
            if key.upper() in os.environ:
                continue  # an explicit env var always wins
            if key == "plex_sso_require_approval" and version < 2 and not value:
                # Pre-2.3 files stored the old insecure default; don't carry it forward.
                continue
            setattr(settings, key, bool(value))
            continue
        # Only fill in if env var left the field empty / None
        if not getattr(settings, key, None) and value:
            try:
                setattr(settings, key, value)
            except Exception:
                pass


def save_service_config(updates: dict[str, Any]) -> None:
    """Persist updates to services.json and apply them to settings in memory.

    Empty strings are treated as None (field cleared).
    """
    from .settings import settings

    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    existing = _load_json()
    existing["_config_version"] = CONFIG_VERSION

    # First pass: explicit values from form
    for key, value in updates.items():
        if key not in CONFIGURABLE_FIELDS:
            continue
        if key in _BOOL_FIELDS:
            normalized: Any = value in ("on", "true", "1", True)
        else:
            normalized = value.strip() if isinstance(value, str) else value
            if not normalized:
                normalized = None
        existing[key] = normalized
        if hasattr(settings, key):
            try:
                setattr(settings, key, normalized)
            except Exception:
                pass

    # Second pass: bool fields absent from the form → False (unchecked checkbox).
    # Only for forms that actually render those checkboxes; otherwise saving an
    # unrelated settings form would silently turn Plex SSO options off.
    for key in _BOOL_FIELDS if _BOOL_FORM_MARKER in updates else ():
        if key in CONFIGURABLE_FIELDS and key not in updates:
            existing[key] = False
            if hasattr(settings, key):
                try:
                    setattr(settings, key, False)
                except Exception:
                    pass

    path.write_text(json.dumps(existing, indent=2))
    try:
        os.chmod(path, 0o600)  # contains API keys and passwords
    except OSError:
        pass


def get_service_config() -> dict[str, Any]:
    """Return current settings values for all configurable fields."""
    from .settings import settings

    return {field: getattr(settings, field, None) for field in CONFIGURABLE_FIELDS}
