"""Configuration management using Pydantic Settings."""

import json
from typing import Annotated, Any, Literal, Optional

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# A list setting that can be given in an env var either as a comma-separated
# string ("a,b") or as a JSON array ('["a","b"]').
CsvList = Annotated[list[str], NoDecode]


def _parse_csv_list(value: Any) -> Any:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return [str(v).strip() for v in parsed if str(v).strip()]
            except ValueError:
                pass
        return [part.strip() for part in text.split(",") if part.strip()]
    return value


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application settings
    app_name: str = Field(default="Arrmate", description="Application name")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO", description="Logging level"
    )
    api_host: str = Field(default="0.0.0.0", description="API server host")
    api_port: int = Field(default=8000, description="API server port")

    # LLM Provider settings
    llm_provider: Literal["ollama", "openai", "anthropic"] = Field(
        default="ollama", description="LLM provider to use"
    )

    # Ollama settings
    ollama_base_url: str = Field(
        default="http://localhost:11434", description="Ollama API base URL"
    )
    ollama_model: str = Field(
        default="qwen2.5:7b",
        description="Ollama model to use (must support tool calling, e.g. qwen2.5:7b, llama3.1:8b)",
    )
    ollama_api_key: Optional[str] = Field(
        default=None, description="Ollama API key (bearer token for authenticated Ollama instances)"
    )

    # OpenAI settings
    openai_api_key: Optional[str] = Field(default=None, description="OpenAI API key")
    openai_model: str = Field(default="gpt-4-turbo-preview", description="OpenAI model to use")
    openai_base_url: Optional[str] = Field(
        default=None, description="Custom OpenAI API base URL"
    )

    # Anthropic settings
    anthropic_api_key: Optional[str] = Field(default=None, description="Anthropic API key")
    anthropic_model: str = Field(
        default="claude-3-5-sonnet-20241022", description="Anthropic model to use"
    )

    # Sonarr settings
    sonarr_url: Optional[str] = Field(
        default=None, description="Sonarr base URL (e.g., http://sonarr:8989)"
    )
    sonarr_api_key: Optional[str] = Field(default=None, description="Sonarr API key")

    # Radarr settings
    radarr_url: Optional[str] = Field(
        default=None, description="Radarr base URL (e.g., http://radarr:7878)"
    )
    radarr_api_key: Optional[str] = Field(default=None, description="Radarr API key")

    # Lidarr settings
    lidarr_url: Optional[str] = Field(
        default=None, description="Lidarr base URL (e.g., http://lidarr:8686)"
    )
    lidarr_api_key: Optional[str] = Field(default=None, description="Lidarr API key")

    # Readarr settings (Project retired - support provided for existing instances)
    readarr_url: Optional[str] = Field(
        default=None, description="Readarr base URL (e.g., http://readarr:8787)"
    )
    readarr_api_key: Optional[str] = Field(default=None, description="Readarr API key")

    # Bazarr settings
    bazarr_url: Optional[str] = Field(
        default=None, description="Bazarr base URL (e.g., http://bazarr:6767)"
    )
    bazarr_api_key: Optional[str] = Field(default=None, description="Bazarr API key")

    # AudioBookshelf settings (Audiobook player/manager)
    audiobookshelf_url: Optional[str] = Field(
        default=None, description="AudioBookshelf base URL (e.g., http://audiobookshelf:13378)"
    )
    audiobookshelf_api_key: Optional[str] = Field(
        default=None, description="AudioBookshelf API token"
    )

    # LazyLibrarian settings (Books/Audiobooks with downloading)
    lazylibrarian_url: Optional[str] = Field(
        default=None, description="LazyLibrarian base URL (e.g., http://lazylibrarian:5299)"
    )
    lazylibrarian_api_key: Optional[str] = Field(
        default=None, description="LazyLibrarian API key"
    )

    # ReadMeABook settings (Audiobook automation & request management)
    readmeabook_url: Optional[str] = Field(
        default=None, description="ReadMeABook base URL (e.g., http://readmeabook:3030)"
    )
    readmeabook_api_key: Optional[str] = Field(
        default=None, description="ReadMeABook API token (Bearer token from login)"
    )

    # Plex Media Server
    plex_url: Optional[str] = Field(
        default=None, description="Plex base URL (e.g., http://plex:32400)"
    )
    plex_token: Optional[str] = Field(
        default=None, description="Plex authentication token (X-Plex-Token)"
    )

    # Authentication settings
    secret_key: str = Field(
        default="", description="Secret key for session signing (auto-generated if empty)"
    )
    auth_data_dir: str = Field(
        default="/data", description="Directory for auth credential storage"
    )
    initial_admin_password: Optional[str] = Field(
        default=None,
        description=(
            "Password for the admin account created on a fresh install. When empty, a "
            "random password is generated and printed once to the container log. "
            "Either way it must be changed at first sign-in."
        ),
    )
    api_token_default_expiry_days: int = Field(
        default=90,
        description="Lifetime of new API tokens when no expiry is requested (0 = no default)",
    )
    api_token_max_expiry_days: int = Field(
        default=365,
        description="Maximum API token lifetime in days (0 = unlimited, allows non-expiring)",
    )

    # Docker service discovery
    docker_network: Optional[str] = Field(
        default=None, description="Docker network name for service discovery"
    )
    enable_service_discovery: bool = Field(
        default=True, description="Enable automatic service discovery"
    )

    # SABnzbd settings
    sabnzbd_url: Optional[str] = Field(
        default=None,
        description="SABnzbd base URL (e.g., http://sabnzbd:8080). "
        "Append /sabnzbd if your instance uses that URL base (e.g., http://sabnzbd:8080/sabnzbd).",
    )
    sabnzbd_api_key: Optional[str] = Field(default=None, description="SABnzbd API key")

    # NZBget settings
    nzbget_url: Optional[str] = Field(
        default=None, description="NZBget base URL (e.g., http://nzbget:6789)"
    )
    nzbget_username: Optional[str] = Field(default=None, description="NZBget username")
    nzbget_password: Optional[str] = Field(default=None, description="NZBget password")

    # qBittorrent settings
    qbittorrent_url: Optional[str] = Field(
        default=None, description="qBittorrent Web UI URL (e.g., http://qbittorrent:8080)"
    )
    qbittorrent_username: Optional[str] = Field(default=None, description="qBittorrent username")
    qbittorrent_password: Optional[str] = Field(default=None, description="qBittorrent password")

    # Transmission settings
    transmission_url: Optional[str] = Field(
        default=None, description="Transmission Web UI URL (e.g., http://transmission:9091)"
    )
    transmission_username: Optional[str] = Field(
        default=None, description="Transmission username (leave blank if no auth)"
    )
    transmission_password: Optional[str] = Field(
        default=None, description="Transmission password"
    )

    # Prowlarr settings
    prowlarr_url: Optional[str] = Field(
        default=None, description="Prowlarr base URL (e.g., http://prowlarr:9696)"
    )
    prowlarr_api_key: Optional[str] = Field(default=None, description="Prowlarr API key")

    # Plex SSO settings (PIN-based OAuth via plex.tv)
    plex_sso_enabled: bool = Field(
        default=False,
        description="Enable 'Sign in with Plex' on the login page",
    )
    plex_sso_default_role: Literal["user", "power_user"] = Field(
        default="user",
        description="Role assigned to new users who sign in via Plex for the first time",
    )
    plex_sso_allowed_emails: CsvList = Field(
        default=[],
        description=(
            "Optional allowlist of Plex email addresses permitted to sign in. "
            "Empty = allow all Plex accounts. "
            "Set via env var as a comma-separated list: PLEX_SSO_ALLOWED_EMAILS=a@b.com,c@d.com"
        ),
    )
    plex_sso_require_approval: Optional[bool] = Field(
        default=None,
        description=(
            "When True, new Plex SSO accounts are created disabled and require "
            "an admin to enable them in the Admin Panel before they can sign in. "
            "Unset (default) = True unless PLEX_SSO_ALLOWED_EMAILS is configured, in "
            "which case allowlisted accounts are enabled automatically."
        ),
    )
    plex_sso_verify_plex_friends: bool = Field(
        default=False,
        description=(
            "When True, new Plex SSO users are auto-approved if they are already "
            "a friend or shared user on your Plex server (bypasses require_approval "
            "for known Plex users). Requires PLEX_TOKEN to be configured."
        ),
    )
    arrmate_base_url: Optional[str] = Field(
        default=None,
        description=(
            "Public base URL used to build the Plex OAuth callback URL "
            "(e.g. https://arrmate.example.com). Auto-detected from request if not set."
        ),
    )

    # TMDB (The Movie Database) — powers the Discover page
    tmdb_api_key: Optional[str] = Field(
        default=None,
        description="TMDB API key for the Discover page (https://www.themoviedb.org/settings/api)",
    )
    lastfm_api_key: Optional[str] = Field(
        default=None,
        description="Last.fm API key for music discovery (https://www.last.fm/api/account/create)",
    )

    # Notification webhooks
    slack_webhook_url: Optional[str] = Field(
        default=None, description="Slack webhook URL for request notifications"
    )
    discord_webhook_url: Optional[str] = Field(
        default=None, description="Discord webhook URL for request notifications"
    )

    # Transcoding settings
    transcode_crf: int = Field(
        default=28,
        description="CRF quality for H265 encoding (18=high quality/large, 28=default, 32=small/lower quality)",
    )
    transcode_preset: str = Field(
        default="medium",
        description="ffmpeg encoding preset (ultrafast/fast/medium/slow/veryslow — slower = smaller file)",
    )
    transcode_allowed_roots: CsvList = Field(
        default=[],
        description=(
            "Allowed root directories for H.265 transcoding (list of absolute paths). "
            "Transcoding is refused entirely until this is set; ffmpeg only processes "
            "files inside these directories. "
            "Set via env var as a comma-separated list: TRANSCODE_ALLOWED_ROOTS=/movies,/tv"
        ),
    )

    # Reverse proxies whose X-Forwarded-For header is trusted (login rate limiting)
    trusted_proxies: CsvList = Field(
        default=[],
        validation_alias=AliasChoices("trusted_proxies", "trusted_proxy"),
        description=(
            "IP addresses or CIDR ranges of reverse proxies in front of Arrmate whose "
            "X-Forwarded-For header may be trusted (e.g. TRUSTED_PROXIES=172.18.0.0/16). "
            "Empty = always use the TCP peer address."
        ),
    )

    def plex_sso_approval_required(self) -> bool:
        """Effective approval policy for brand-new Plex SSO accounts.

        Secure by default: unless an email allowlist is configured, new Plex
        accounts start disabled until an admin approves them.
        """
        if self.plex_sso_require_approval is not None:
            return bool(self.plex_sso_require_approval)
        return not any(e.strip() for e in self.plex_sso_allowed_emails)

    # CSRF: extra origins allowed to POST to /web/* (Host/X-Forwarded-Host and
    # ARRMATE_BASE_URL are always allowed)
    csrf_trusted_origins: CsvList = Field(
        default=[],
        description=(
            "Additional origins allowed to submit state-changing web requests, "
            "comma-separated (e.g. https://arrmate.example.com)."
        ),
    )
    csrf_protection: bool = Field(
        default=True,
        description="Reject cross-site POST/PUT/PATCH/DELETE requests to /web/* (Origin check)",
    )

    # Interactive API docs (/docs, /redoc, /openapi.json)
    api_docs: Literal["admin", "public", "disabled"] = Field(
        default="admin",
        description="Who may view the API docs: admin (signed-in admins), public, or disabled",
    )

    @field_validator(
        "plex_sso_allowed_emails", "transcode_allowed_roots", "trusted_proxies",
        "csrf_trusted_origins",
        mode="before",
    )
    @classmethod
    def _split_csv_lists(cls, value: Any) -> Any:
        return _parse_csv_list(value)


# Global settings instance
settings = Settings()
