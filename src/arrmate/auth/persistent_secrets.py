"""Instance secrets that are generated once and persisted in the data dir.

Used for the session signing key (when SECRET_KEY is not set) and the Plex
client identifier, so neither changes across restarts. Files are created
with 0600 permissions and never overwritten.
"""

import logging
import os
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

SECRET_KEY_FILE = "secret_key"
PLEX_CLIENT_ID_FILE = "plex_client_id"

_cache: dict[str, str] = {}


def _data_dir() -> Path:
    from ..config.settings import settings
    return Path(settings.auth_data_dir)


def load_or_create(filename: str, generate: Callable[[], str]) -> str:
    """Return the value stored in ``<data dir>/<filename>``, creating it if needed.

    Safe against concurrent workers: the file is created with O_EXCL, and a
    loser of the race reads the winner's value. Raises OSError when the data
    directory is not writable and no value exists yet.
    """
    path = _data_dir() / filename
    key = str(path)
    if key in _cache:
        return _cache[key]

    value = _read(path)
    if not value:
        path.parent.mkdir(parents=True, exist_ok=True)
        new_value = generate()
        try:
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            value = _read(path)
        else:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(new_value + "\n")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            logger.info("Generated and saved %s in the data directory", filename)
            value = new_value
        if not value:
            raise OSError(f"could not read or create {path}")

    _cache[key] = value
    return value


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
