# Authentication

Login is always required. Users live in `users.db` in the data directory (`/data` in Docker) and have one of three roles:

| Role | What they can do |
|------|-----------------|
| **user** | Browse the library, run read-only commands, submit media requests. Cannot delete, remove or transcode. |
| **power_user** | Everything a user can do, plus delete/remove (with confirmation), transcode, manage downloads and approve requests |
| **admin** | Full access, including settings, user management and the API docs |

## First sign-in

On a fresh install Arrmate creates an `admin` account with a **random password that is printed once to the container log**:

```bash
docker compose logs arrmate | grep -A3 "ARRMATE:"
```

Sign in with it and you will be asked to choose a new password straight away. Until you do, the web UI only shows the change-password page and `POST /api/v1/auth/token` refuses to issue API tokens.

To choose the initial password yourself (for example in automated deployments), set `INITIAL_ADMIN_PASSWORD` before the first start. It still has to be changed at first sign-in.

> **Upgrading from 2.2.x or earlier:** if your admin account still uses the old factory password `changeme123`, Arrmate replaces it with a random password at startup, prints the new one to the container log and revokes that account's API tokens. Accounts with any other password are not touched.

## Recovery

Lost the initial password, or locked out of the admin account?

```bash
docker exec -u arrmate arrmate arrmate reset-admin-password            # resets "admin"
docker exec -u arrmate arrmate arrmate reset-admin-password -u alice   # any local account
```

This prints a new random password, forces a password change at the next sign-in, signs the account out everywhere and revokes its API tokens. Run it as the `arrmate` user (`-u arrmate`) so the database files keep the right owner.

## Inviting users

Admin Panel (`/web/admin`) → **Invite Links**. Pick a role, send the link; the person registers their own account.

## Plex sign-in (SSO)

Enable with `PLEX_SSO_ENABLED=true` or in Settings → Auth.

**New Plex accounts need admin approval by default.** The first time someone signs in with Plex, a disabled account is created and admins get a notification. Enable the account in the Admin Panel to let them in.

| Setting | Effect |
|---------|--------|
| `PLEX_SSO_ALLOWED_EMAILS=a@x.com,b@y.com` | Only these Plex accounts may sign in. When set, and `PLEX_SSO_REQUIRE_APPROVAL` is not, allowlisted accounts are enabled automatically. |
| `PLEX_SSO_REQUIRE_APPROVAL=true/false` | Explicitly require (or skip) admin approval for new accounts. Unset = require approval unless an allowlist is configured. |
| `PLEX_SSO_VERIFY_PLEX_FRIENDS=true` | Auto-approve people who are already friends/shared users on your Plex server (needs `PLEX_TOKEN`). |
| `PLEX_SSO_DEFAULT_ROLE=user/power_user` | Role given to new Plex accounts. |

## Sessions

- Session cookies are signed. If `SECRET_KEY` is not set, a random key is generated once and saved to `/data/secret_key` (mode 0600), so sessions survive restarts.
- Every request re-checks the user in the database: disabling, deleting or demoting a user takes effect immediately.
- Signing out, changing your password or a password reset invalidates all of that user's other sessions.
- Cookies are HttpOnly, SameSite=Lax and Secure (set `COOKIE_SECURE=false` only for plain-HTTP setups).
- State-changing requests to `/web/*` must come from Arrmate's own origin (CSRF check). If you reach Arrmate under several hostnames, list the extra ones in `CSRF_TRUSTED_ORIGINS`.

## Login rate limiting

- 10 attempts per minute per client IP, and 10 failed attempts per 15 minutes per username.
- The client IP is the TCP peer address. Behind a reverse proxy, set `TRUSTED_PROXIES` (IPs/CIDRs of your proxies, e.g. `172.18.0.0/16`) so Arrmate uses the address from `X-Forwarded-For`; otherwise that header is ignored.

## API authentication

API requests use Bearer tokens. Create one at `/web/api-tokens` or exchange a username and password:

```bash
curl -X POST http://localhost:8000/api/v1/auth/token \
  -H "Content-Type: application/json" \
  -d '{"username": "alice", "password": "…", "token_name": "my script"}'

curl -H "Authorization: Bearer amt_…" http://localhost:8000/api/v1/services
```

Tokens expire after `API_TOKEN_DEFAULT_EXPIRY_DAYS` (90) unless you request a shorter lifetime, and never live longer than `API_TOKEN_MAX_EXPIRY_DAYS` (365). Set both to `0` to allow non-expiring tokens. Revoke tokens at `/web/api-tokens` or with `DELETE /api/v1/auth/token`.

Interactive API docs (`/docs`, `/redoc`, `/openapi.json`) are visible to signed-in admins only. `API_DOCS=public` makes them public; `API_DOCS=disabled` turns them off.

`/health` is always open.

## Legacy `auth.json`

Versions before 0.6 stored a single user in `auth.json`. It is imported into `users.db` as an admin on first start and then renamed to `auth.json.migrated`; it is no longer accepted for sign-in.

## Notes

- Passwords are bcrypt-hashed. API tokens are stored as SHA-256 hashes.
- `secret_key`, `plex_client_id` and `services.json` in the data directory are written with 0600 permissions. Keep the data volume private.
