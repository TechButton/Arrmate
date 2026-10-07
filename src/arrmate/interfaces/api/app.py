"""FastAPI REST API interface for Arrmate."""

import logging
from importlib.metadata import version as _pkg_version
from pathlib import Path
from typing import Dict, List, Optional

try:
    _VERSION = _pkg_version("arrmate")
except Exception:
    _VERSION = "1.0.0"

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ...auth.csrf import origin_allowed
from ...auth.dependencies import AuthRedirectException, get_api_user, require_admin
from ...auth import user_db
from ...auth.rate_limit import get_client_ip, login_limiter, login_user_limiter, username_key
from ...clients.discovery import discover_services
from ...config.service_config import apply_saved_config
from ...config.settings import settings
from ...core.command_parser import CommandParser
from ...core.executor import Executor
from ...core.intent_engine import IntentEngine
from ...core.models import ExecutionResult, ServiceInfo
from ...core.redact import install_log_redaction, safe_error
from ..web.routes import auth_router, router as web_router

logger = logging.getLogger(__name__)

# Scrub API keys/tokens from every log record (incl. httpx request logs).
install_log_redaction()


# ── Request / Response models ─────────────────────────────────────────────────

class TokenLoginRequest(BaseModel):
    """Login with username + password to obtain an API token."""
    username: str = Field(..., description="Arrmate username")
    password: str = Field(..., description="Account password")
    token_name: str = Field(default="API Token", description="Friendly name for this token")
    expires_days: Optional[int] = Field(
        default=None,
        description=(
            "Token lifetime in days. Omit for the server default "
            "(API_TOKEN_DEFAULT_EXPIRY_DAYS); capped at API_TOKEN_MAX_EXPIRY_DAYS."
        ),
    )


class TokenLoginResponse(BaseModel):
    token: str = Field(description="Bearer token — store securely, shown only once")
    token_id: str
    username: str
    role: str
    expires_at: Optional[str] = None
    note: str = "Store this token now — it will not be shown again."


class CommandRequest(BaseModel):
    """Request model for command execution."""
    command: str = Field(..., description="Natural language command to execute", max_length=2000)
    dry_run: bool = Field(default=False, description="Parse only, don't execute")


class CommandResponse(BaseModel):
    """Response model for command execution."""
    success: bool
    message: str
    intent: Dict
    result: ExecutionResult | None = None


class UserInfo(BaseModel):
    user_id: str
    username: str
    role: str


# ── FastAPI app ───────────────────────────────────────────────────────────────

_PUBLIC_DOCS = settings.api_docs == "public"

app = FastAPI(
    title="Arrmate API",
    description=(
        "Natural language interface for media management.\n\n"
        "**Authentication**: All `/api/v1/*` endpoints require a Bearer token.\n"
        "Create tokens at `/web/api-tokens` or via `POST /api/v1/auth/token`."
    ),
    version=_VERSION,
    # Docs are admin-only by default (API_DOCS=admin|public|disabled); the
    # admin-only variants are registered below behind require_admin.
    docs_url="/docs" if _PUBLIC_DOCS else None,
    redoc_url="/redoc" if _PUBLIC_DOCS else None,
    openapi_url="/openapi.json" if _PUBLIC_DOCS else None,
)

if settings.api_docs == "admin":
    from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
    from fastapi.responses import JSONResponse

    @app.get("/openapi.json", include_in_schema=False, dependencies=[Depends(require_admin)])
    async def _admin_openapi() -> JSONResponse:
        return JSONResponse(app.openapi())

    @app.get("/docs", include_in_schema=False, dependencies=[Depends(require_admin)])
    async def _admin_swagger():
        return get_swagger_ui_html(openapi_url="/openapi.json", title="Arrmate API")

    @app.get("/redoc", include_in_schema=False, dependencies=[Depends(require_admin)])
    async def _admin_redoc():
        return get_redoc_html(openapi_url="/openapi.json", title="Arrmate API")


@app.middleware("http")
async def csrf_origin_check(request: Request, call_next):
    """Reject cross-site state-changing requests to the cookie-authenticated web UI."""
    if (
        settings.csrf_protection
        and request.method not in ("GET", "HEAD", "OPTIONS")
        and request.url.path.startswith("/web/")
        and not origin_allowed(request)
    ):
        logger.warning(
            "Blocked cross-site %s %s (Origin=%r)",
            request.method, request.url.path, request.headers.get("origin"),
        )
        return Response(content="Cross-site request blocked", status_code=403)
    return await call_next(request)

# Mount static files
static_dir = Path(__file__).parent.parent / "web" / "static"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


# Exception handler for auth redirects
@app.exception_handler(AuthRedirectException)
async def auth_redirect_handler(request: Request, exc: AuthRedirectException):
    if exc.is_htmx:
        if exc.login_url == "/web/change-password":
            return Response(status_code=204)
        return Response(status_code=200, headers={"HX-Redirect": exc.login_url})
    return RedirectResponse(url=exc.login_url, status_code=303)


# Include web routers
app.include_router(auth_router)
app.include_router(web_router)

# Global components (initialized on startup)
parser = None
engine = None
executor = None


@app.on_event("startup")
async def startup_event() -> None:
    global parser, engine, executor
    apply_saved_config()
    try:
        user_db.init_db()
    except Exception as e:
        logging.getLogger(__name__).warning("user_db init failed: %s", e)
    services = await discover_services()
    available = [name for name, info in services.items() if info.available]
    parser = CommandParser(available_services=available or None)
    engine = IntentEngine()
    executor = Executor()

    # Transcoding fails closed without path restrictions — tell the operator why
    if (settings.sonarr_url or settings.radarr_url) and not settings.transcode_allowed_roots:
        logger.warning(
            "TRANSCODE_ALLOWED_ROOTS is not set, so H.265 transcoding is disabled. "
            "Set it to your media directories (e.g. /movies,/tv) to enable it."
        )

    # Start background download tracker (polls Sonarr/Radarr every 5 min)
    import asyncio as _asyncio
    from ...core.download_tracker import run_tracker
    _asyncio.create_task(run_tracker())


@app.on_event("shutdown")
async def shutdown_event() -> None:
    if parser:
        await parser.close()


# ── Public endpoints ──────────────────────────────────────────────────────────

@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/web/")


@app.get("/health", tags=["meta"])
async def health() -> Dict[str, str]:
    """Health check — no auth required."""
    return {"status": "ok", "version": _VERSION}


# ── Auth endpoints ────────────────────────────────────────────────────────────

@app.post("/api/v1/auth/token", response_model=TokenLoginResponse, tags=["auth"])
async def login_for_token(req: TokenLoginRequest, request: Request) -> TokenLoginResponse:
    """Exchange username + password for an expiring API Bearer token.

    The token is shown **only once** in the response — store it securely.
    Subsequent requests must include `Authorization: Bearer <token>`.
    """
    allowed, retry_after = await login_limiter.check(get_client_ip(request))
    user_blocked, user_retry = await login_user_limiter.is_blocked(username_key(req.username))
    if not allowed or user_blocked:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please try again later.",
            headers={"Retry-After": str(max(retry_after, user_retry))},
        )

    db_user = user_db.verify_user(req.username, req.password)
    if not db_user:
        await login_user_limiter.hit(username_key(req.username))
        raise HTTPException(status_code=401, detail="Invalid username or password")
    await login_user_limiter.reset(username_key(req.username))
    if not db_user.get("enabled"):
        raise HTTPException(status_code=403, detail="Account is disabled")
    if db_user.get("must_change_password"):
        raise HTTPException(
            status_code=403,
            detail="Password change required. Sign in to the web UI and set a new "
                   "password before requesting API tokens.",
        )

    token_id, plain_token = user_db.create_api_token(
        user_id=db_user["id"],
        name=req.token_name,
        expires_days=req.expires_days,
    )
    # Fetch the record to get expires_at
    tokens = user_db.list_api_tokens(db_user["id"])
    record = next((t for t in tokens if t["id"] == token_id), {})

    return TokenLoginResponse(
        token=plain_token,
        token_id=token_id,
        username=db_user["username"],
        role=db_user["role"],
        expires_at=record.get("expires_at"),
    )


@app.delete("/api/v1/auth/token", status_code=204, tags=["auth"])
async def revoke_current_token(user: dict = Depends(get_api_user)) -> None:
    """Revoke the token used to make this request (logout for API clients)."""
    user_db.delete_api_token(user["token_id"], user["user_id"])


# ── User endpoints ────────────────────────────────────────────────────────────

@app.get("/api/v1/user", response_model=UserInfo, tags=["user"])
async def get_current_user(user: dict = Depends(get_api_user)) -> UserInfo:
    """Return the authenticated user's info."""
    return UserInfo(
        user_id=user["user_id"],
        username=user["username"],
        role=user["role"],
    )


# ── Core endpoints ────────────────────────────────────────────────────────────

@app.post("/api/v1/execute", response_model=CommandResponse, tags=["commands"])
async def execute_command(
    request: CommandRequest,
    user: dict = Depends(get_api_user),
) -> CommandResponse:
    """Execute a natural language media command.

    Roles:
    - **admin / power_user**: full access
    - **user**: read-only commands only (destructive actions blocked)
    """
    try:
        intent = await parser.parse(request.command)

        if request.dry_run:
            return CommandResponse(
                success=True,
                message="Command parsed successfully (dry run)",
                intent=intent.model_dump(),
                result=None,
            )

        enriched_intent = await engine.enrich(intent)
        errors = engine.validate(enriched_intent)
        if errors:
            raise HTTPException(
                status_code=400,
                detail={"message": "Validation failed", "errors": errors},
            )

        # Block destructive actions (deletes, and transcodes which overwrite
        # originals) for anyone below power_user
        from ...core.models import ActionType
        restricted = {ActionType.REMOVE, ActionType.DELETE, ActionType.TRANSCODE}
        if enriched_intent.action in restricted and user.get("role") not in (
            "admin", "power_user"
        ):
            raise HTTPException(
                status_code=403,
                detail="Your role does not allow destructive commands",
            )

        result = await executor.execute(enriched_intent)
        return CommandResponse(
            success=result.success,
            message=result.message,
            intent=enriched_intent.model_dump(),
            result=result,
        )

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=safe_error(e))
    except Exception as e:
        logger.exception("Unhandled error in execute_command: %s", e)
        raise HTTPException(status_code=500, detail="An internal error occurred")


@app.get(
    "/api/v1/services",
    response_model=Dict[str, ServiceInfo],
    tags=["services"],
)
async def get_services(user: dict = Depends(get_api_user)) -> Dict[str, ServiceInfo]:
    """Get status of all configured media services."""
    try:
        return await discover_services()
    except Exception:
        logger.exception("Service discovery failed")
        raise HTTPException(status_code=500, detail="An internal error occurred")


@app.get("/api/v1/config", tags=["meta"])
async def get_config(user: dict = Depends(get_api_user)) -> Dict[str, str]:
    """Get current application configuration (sanitized, no secrets)."""
    config = {
        "llm_provider": settings.llm_provider,
        "log_level": settings.log_level,
        "api_port": str(settings.api_port),
    }
    if settings.llm_provider == "ollama":
        config["ollama_url"] = settings.ollama_base_url
        config["ollama_model"] = settings.ollama_model
    elif settings.llm_provider == "openai":
        config["openai_model"] = settings.openai_model
    elif settings.llm_provider == "anthropic":
        config["anthropic_model"] = settings.anthropic_model
    return config


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        app,
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.log_level.lower(),
    )
