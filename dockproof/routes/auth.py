import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from hmac import compare_digest
from urllib.parse import quote, unquote, urlsplit

from authlib.integrations.httpx_client import AsyncOAuth2Client
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from dockproof.database import get_session
from dockproof.models import utcnow
from dockproof.release_models import DashboardSession

router = APIRouter(prefix="/auth", tags=["auth"])
SESSION_COOKIE = "dockproof_session"
SIGN_IN_COOKIE = "dockproof_sign_in"
LEGACY_SESSION_COOKIE = "pr_agent_session"


@dataclass(frozen=True)
class Actor:
    id: int
    login: str
    reviewer: bool


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def is_fake(settings) -> bool:
    origin = urlsplit(settings.web_url)
    return (
        settings.app_mode == "local"
        and settings.release_provider == "fake"
        and origin.hostname in {"localhost", "127.0.0.1", "::1"}
    )


def check_origin(request: Request) -> None:
    if request.headers.get("origin") != request.app.state.settings.web_url.rstrip("/"):
        raise HTTPException(403, detail={"code": "origin_denied"})


async def member(request: Request, db: AsyncSession = Depends(get_session)) -> Actor:
    settings = request.app.state.settings
    token = request.cookies.get(SESSION_COOKIE) or request.cookies.get(LEGACY_SESSION_COOKIE, "")
    session = await db.get(DashboardSession, token_hash(token)) if token else None
    if not session or session.expires_at.replace(tzinfo=utcnow().tzinfo) <= utcnow():
        raise HTTPException(401, detail={"code": "sign_in_required"})
    fake_actor = session.actor == 0 and is_fake(settings)
    if not fake_actor and session.actor not in settings.allowed_user_ids:
        raise HTTPException(403, detail={"code": "membership_required"})
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        check_origin(request)
        if not compare_digest(session.csrf, request.headers.get("x-csrf-token", "")):
            raise HTTPException(403, detail={"code": "csrf_failed"})
    request.state.dashboard_session = session
    return Actor(session.actor, session.login, fake_actor or session.actor in settings.reviewer_ids)


async def reviewer(actor: Actor = Depends(member)) -> Actor:
    if not actor.reviewer:
        raise HTTPException(403, detail={"code": "reviewer_required"})
    return actor


async def hosted_access(request: Request, db: AsyncSession = Depends(get_session)) -> None:
    if request.app.state.settings.app_mode == "hosted":
        await member(request, db)


def dashboard_return(value: str) -> str:
    if value in {"/", "/repositories", "/releases"}:
        return value
    if re.fullmatch(r"/\?review=[A-Za-z0-9_-]{1,100}", value):
        return value
    return "/"


async def create_session(request: Request, db: AsyncSession, actor: int, login: str, return_to: str = "/"):
    settings = request.app.state.settings
    token = secrets.token_urlsafe(32)
    db.add(
        DashboardSession(
            token_hash=token_hash(token),
            actor=actor,
            login=login,
            csrf=secrets.token_urlsafe(32),
            expires_at=utcnow() + timedelta(hours=8),
        )
    )
    await db.commit()
    response = RedirectResponse(settings.web_url.rstrip("/") + dashboard_return(return_to), status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=28800,
        httponly=True,
        secure=settings.app_mode == "hosted",
        samesite="lax",
    )
    response.delete_cookie(SIGN_IN_COOKIE)
    return response


def oauth_client(settings) -> AsyncOAuth2Client:
    return AsyncOAuth2Client(
        settings.github_oauth_client_id,
        settings.github_oauth_client_secret,
        code_challenge_method="S256",
        token_endpoint_auth_method="client_secret_post",
        redirect_uri=settings.web_url.rstrip("/") + settings.api_prefix + "/auth/callback",
        timeout=10,
    )


@router.get("/login")
async def login(request: Request, return_to: str = "/"):
    settings = request.app.state.settings
    if not settings.github_oauth_client_id or not settings.github_oauth_client_secret:
        raise HTTPException(503, detail={"code": "oauth_unconfigured"})
    verifier = secrets.token_urlsafe(48)
    async with oauth_client(settings) as client:
        url, state = client.create_authorization_url(
            "https://github.com/login/oauth/authorize",
            code_verifier=verifier,
        )
    response = RedirectResponse(url)
    response.set_cookie(
        SIGN_IN_COOKIE,
        ".".join((state, verifier, quote(dashboard_return(return_to), safe=""))),
        max_age=600,
        httponly=True,
        secure=settings.app_mode == "hosted",
        samesite="lax",
    )
    return response


@router.get("/callback")
async def callback(
    request: Request, state: str = "", code: str = "", db: AsyncSession = Depends(get_session)
):
    expected, _, sign_in = request.cookies.get(SIGN_IN_COOKIE, "").partition(".")
    verifier, _, target = sign_in.partition(".")
    if not expected or not verifier or not code or not compare_digest(expected, state):
        raise HTTPException(400, detail={"code": "oauth_state_invalid"})
    settings = request.app.state.settings
    try:
        async with oauth_client(settings) as client:
            await client.fetch_token(
                "https://github.com/login/oauth/access_token",
                code=code,
                code_verifier=verifier,
            )
            response = await client.get(
                "https://api.github.com/user",
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2026-03-10",
                },
            )
            response.raise_for_status()
            user = response.json()
            actor = int(user["id"])
            login_name = str(user["login"])[:100]
    except Exception:
        raise HTTPException(502, detail={"code": "oauth_exchange_failed"}) from None
    if actor not in settings.allowed_user_ids:
        raise HTTPException(403, detail={"code": "membership_required"})
    return await create_session(request, db, actor, login_name, unquote(target))


@router.post("/local")
async def local_login(request: Request, db: AsyncSession = Depends(get_session)):
    if not is_fake(request.app.state.settings):
        raise HTTPException(404)
    check_origin(request)
    return await create_session(request, db, 0, "local-demo-reviewer")


@router.get("/session")
async def session_info(request: Request, actor: Actor = Depends(member)):
    return {
        "id": actor.id,
        "login": actor.login,
        "reviewer": actor.reviewer,
        "csrf": request.state.dashboard_session.csrf,
        "expires_at": request.state.dashboard_session.expires_at.replace(tzinfo=utcnow().tzinfo),
    }


@router.post("/logout")
async def logout(
    request: Request, db: AsyncSession = Depends(get_session), actor: Actor = Depends(member)
):
    await db.delete(request.state.dashboard_session)
    await db.commit()
    response = RedirectResponse(
        request.app.state.settings.web_url.rstrip("/") + "/", status_code=303
    )
    response.delete_cookie(SESSION_COOKIE)
    response.delete_cookie(LEGACY_SESSION_COOKIE)
    return response
