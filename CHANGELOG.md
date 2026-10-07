# Changelog

All notable changes to Arrmate are documented here. Older release notes are in
the "What's New" section of the [README](README.md).

## [2.3.0] — 2026-10-07

Security release. Everyone running Arrmate, especially instances reachable
from the internet, should upgrade. After upgrading:

1. Check the container log for an `ARRMATE:` banner. If one is shown, your admin
   password was the factory default and has been replaced; sign in with the
   printed password and choose a new one.
2. Review your users (Admin Panel) and API tokens (`/web/api-tokens`) and
   revoke anything you don't recognise. If your instance was exposed with the
   default password, assume it was accessed and also rotate the API keys of the
   services configured in Arrmate (Plex, Sonarr, Radarr, SABnzbd, ...).
3. If Arrmate runs behind a reverse proxy, set `TRUSTED_PROXIES`.
4. If you use transcoding, set `TRANSCODE_ALLOWED_ROOTS`.

### Security

- **High: Plex token theft / SSRF via `/web/plex/thumb`.** The thumbnail proxy
  appended a user-supplied path to `PLEX_URL` and sent the server's
  `X-Plex-Token`, so a crafted path (e.g. `@attacker.tld/x`) delivered the
  token to another host; the upstream content type was passed through, allowing
  XSS on Arrmate's origin. Only relative `/library/...` and `/playlists/...` paths
  are now accepted, the target host is verified to be the Plex server,
  redirects are not followed, only raster `image/*` responses are returned and
  `X-Content-Type-Options: nosniff` is set.
- **High: default admin credentials and unrestricted API tokens.** Fresh
  installs created `admin` / `changeme123`, the login page displayed those
  credentials to anonymous visitors, and `POST /api/v1/auth/token` issued
  non-expiring tokens without requiring the password change. The initial
  password is now random (printed once to the container log), credentials are
  never displayed, tokens are refused (and existing tokens rejected) while a
  password change is pending, and API tokens expire.
- **High: low-privilege users could start destructive transcodes.** The
  transcoder overwrites original files, but the `user` role could trigger it
  (web `mode=transcode` or an LLM-parsed command, and via the API), anyone
  could cancel jobs, and paths were not restricted when
  `TRANSCODE_ALLOWED_ROOTS` was unset. Transcoding now requires power_user or
  admin everywhere, cancel/status require power_user, and transcoding is
  refused until `TRANSCODE_ALLOWED_ROOTS` is set.
- **High: login rate limit bypass.** The limiter keyed on the client-supplied
  `X-Forwarded-For` header. It now uses the TCP peer address, honours
  `X-Forwarded-For` only from `TRUSTED_PROXIES` (right-most untrusted hop), and
  additionally limits failed attempts per username.
- **Medium: Plex SSO open by default.** With no allowlist, any Plex account
  could sign in and was auto-created as an enabled user. New Plex accounts now
  require admin approval unless an email allowlist is configured.
- **Medium: sessions not revocable.** Session cookies carried the role and
  were trusted for 24 hours. Users are now re-loaded from the database on every
  request (disabled/deleted users are rejected, the database role is used), and
  logout or a password change invalidates the user's other sessions.
- **Medium: session secret regenerated on restart.** With `SECRET_KEY` empty
  (the compose default) a new key was generated at every start. It is now
  generated once and stored in the data directory (`secret_key`, mode 0600);
  the Plex client identifier is persisted the same way.
- **Medium: legacy `auth.json` still accepted after migration.** An old
  single-user password kept working as an admin login. `auth.json` is now
  renamed to `auth.json.migrated` once `users.db` is in use and the fallback is
  gone, as are the unused legacy credential routes.
- **Medium: delete confirmation could delete a different item.** Confirming a
  delete re-ran the LLM on the original text. The confirmation now carries a
  signed, user-bound, single-use, 5-minute token of the exact resolved item,
  and that is what gets deleted.
- **Medium: API keys exposed in error messages and logs.** SABnzbd,
  LazyLibrarian, TMDB and Last.fm keys travel in query strings and appeared in
  user-visible errors (and httpx request logs). Errors and all log records are
  now redacted centrally, and unexpected command errors show a generic message.
- **Low:** Python tracebacks are no longer shown in the web UI; API docs are
  admin-only by default; cross-site POST/PUT/PATCH/DELETE requests to `/web/*`
  are rejected (Origin check); `/web/downloads/status` and
  `/web/downloads/speed` now require power_user; `services.json` is written
  with 0600 permissions; the production image no longer installs test/lint
  tools.

### Changed — behaviour you need to know about

- **Initial admin password is random.** On a fresh install look for the
  `ARRMATE:` banner in the container log, or set `INITIAL_ADMIN_PASSWORD`
  beforehand. Existing installs still using `changeme123` get a new random
  password at startup (printed to the log) and that account's API tokens are
  revoked. Recover with
  `docker exec -u arrmate arrmate arrmate reset-admin-password`.
- **Plex SSO approval is on by default.** `PLEX_SSO_REQUIRE_APPROVAL` now
  defaults to "require approval unless `PLEX_SSO_ALLOWED_EMAILS` is set".
  New Plex users appear disabled in the Admin Panel until you enable them.
  Set `PLEX_SSO_REQUIRE_APPROVAL=false` to restore auto-approval. A "require
  approval: off" value saved by the UI of an older version is ignored once.
- **API tokens expire.** New tokens default to `API_TOKEN_DEFAULT_EXPIRY_DAYS`
  (90) and are capped at `API_TOKEN_MAX_EXPIRY_DAYS` (365). Existing tokens
  without an expiry get one 90 days from the first start of this version. Set
  both settings to `0` to allow non-expiring tokens again.
- **Transcoding needs `TRANSCODE_ALLOWED_ROOTS`** (comma-separated media
  directories) and a power_user/admin account.
- **Behind a reverse proxy, set `TRUSTED_PROXIES`** (IPs/CIDRs), otherwise all
  clients share the proxy's rate-limit bucket. `TRUSTED_PROXY` is accepted too.
- **Signing out signs you out on all devices**, and changing your password
  ends your other sessions.
- **Existing sessions** from before the upgrade remain valid only if
  `SECRET_KEY` was set; otherwise everyone signs in again once.
- **API docs** (`/docs`, `/redoc`, `/openapi.json`) require a signed-in admin.
  `API_DOCS=public` restores public docs, `API_DOCS=disabled` removes them.
- **Cross-site form posts are rejected.** If you reach Arrmate under several
  hostnames and see "Cross-site request blocked", add them to
  `CSRF_TRUSTED_ORIGINS`.
- Unexpected command errors show a generic message; admins still see a
  redacted technical detail, and full details are in the server log.

### Added

- `arrmate reset-admin-password [--username NAME]` CLI command.
- Settings: `INITIAL_ADMIN_PASSWORD`, `TRUSTED_PROXIES`,
  `API_TOKEN_DEFAULT_EXPIRY_DAYS`, `API_TOKEN_MAX_EXPIRY_DAYS`,
  `CSRF_TRUSTED_ORIGINS`, `CSRF_PROTECTION`, `API_DOCS`. All compose files pass
  them (and `TRANSCODE_ALLOWED_ROOTS`, `COOKIE_SECURE`) through.

### Fixed

- `TRANSCODE_ALLOWED_ROOTS` and `PLEX_SSO_ALLOWED_EMAILS` given as documented
  (comma-separated) crashed startup; both forms (CSV and JSON array) now work.
- Saving any Settings form silently switched the Plex SSO checkboxes off.
- Changing the password accepted 4-character passwords and then silently did
  not change anything; the minimum is now consistently 8 characters.
- `POST /api/v1/auth/token` returned 500 instead of 401 on a fresh database.
- `docker-compose.prod.yml` / `docker-compose.yml` failed with "depends on
  undefined service ollama" when the Ollama service was commented out.
- `docker/Dockerfile` used `python:3.15-rc-alpine`, which could not run the
  entrypoint; it now uses `python:3.12-slim` like the main Dockerfile.
- Dev/test tools moved from `requirements.txt` to `requirements-dev.txt`.
- The test suite no longer reads the developer's `.env` and has a working
  `client` fixture.
