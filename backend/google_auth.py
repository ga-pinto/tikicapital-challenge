"""Acceso opcional con Google para billeteras existentes."""

import hmac
import logging
import os
import secrets
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from requests import Session as HttpSession

from .auth import (
    TOKEN_PATTERN,
    BearerCredentials,
    Db,
    Pepper,
    Session,
    TokenHash,
    User,
    get_token_hash,
    issue_session,
    token_hash,
    unauthorized,
    verify_password,
)
from .db import Database

router = APIRouter(prefix="/auth/google", tags=["auth"])
CHALLENGE_TTL = 5 * 60
BROWSER_COOKIE = "tikicapital_google_browser"


@dataclass(frozen=True)
class GoogleSettings:
    client_id: str
    origin: str


def load_google_settings() -> GoogleSettings | None:
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if not client_id:
        return None
    origin = os.getenv("GOOGLE_LOGIN_ORIGIN", "").strip()
    try:
        parsed = urlsplit(origin)
        allowed_scheme = parsed.scheme == "https" or (
            parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        )
        host = parsed.hostname or ""
        hostname = f"[{host}]" if ":" in host else host
        port = parsed.port
        default_port = 443 if parsed.scheme == "https" else 80
        address = f"{hostname}:{port}" if port is not None and port != default_port else hostname
        if (
            allowed_scheme and host and origin == f"{parsed.scheme}://{address}"
            and client_id.endswith(".apps.googleusercontent.com")
        ):
            return GoogleSettings(client_id, origin)
    except ValueError:
        pass
    logging.getLogger(__name__).warning("Inicio con Google desactivado. Revisa GOOGLE_CLIENT_ID y GOOGLE_LOGIN_ORIGIN.")
    return None


def get_google_settings(request: Request) -> GoogleSettings | None:
    return request.app.state.google_settings


OptionalGoogleSettings = Annotated[GoogleSettings | None, Depends(get_google_settings)]


def google_request_settings(request: Request, settings: OptionalGoogleSettings) -> GoogleSettings:
    if settings is None:
        raise HTTPException(404, "El inicio de sesión con Google está desactivado.")
    if request.headers.get("origin") != settings.origin:
        raise HTTPException(403, "El origen de la solicitud no está autorizado.")
    return settings


GoogleRequest = Annotated[GoogleSettings, Depends(google_request_settings)]


class GoogleCredential(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credential: SecretStr = Field(min_length=1, max_length=8192)
    nonce: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class GoogleLink(GoogleCredential):
    password: SecretStr = Field(min_length=1, max_length=128)


def session_account(connection: sqlite3.Connection, hashed: str) -> sqlite3.Row:
    row = connection.execute(
        """
        SELECT u.id, u.role, u.password_hash, s.auth_method,
               EXISTS (SELECT 1 FROM google_identities WHERE user_id = u.id) AS linked
          FROM sessions s JOIN users u ON u.id = s.user_id
         WHERE s.token_hash = ? AND s.expires_at > ?
        """,
        (hashed, int(time.time())),
    ).fetchone()
    if row is None:
        raise unauthorized("La sesión venció o ya no es válida.")
    return row


def can_link(account: sqlite3.Row) -> bool:
    return account["role"] == "USER" and account["auth_method"] == "PASSWORD"


def require_link_account(connection: sqlite3.Connection, hashed: str) -> sqlite3.Row:
    account = session_account(connection, hashed)
    if not can_link(account):
        raise HTTPException(403, "Vincula Google desde una sesión de usuario iniciada con contraseña.")
    return account


@router.get("/config")
def google_config(response: Response, settings: OptionalGoogleSettings) -> dict[str, str | None]:
    response.headers["Cache-Control"] = "no-store"
    return {"client_id": settings.client_id if settings else None}


@router.get("/link")
def google_link_status(
    response: Response, database: Db, hashed: TokenHash, settings: OptionalGoogleSettings
) -> dict[str, bool]:
    with database.read() as connection:
        account = session_account(connection, hashed)
    response.headers["Cache-Control"] = "no-store"
    return {"linked": bool(account["linked"]), "can_link": settings is not None and can_link(account)}


@router.post("/challenge")
def google_challenge(
    request: Request, response: Response, database: Db, credentials: BearerCredentials,
    settings: GoogleRequest,
) -> dict[str, str]:
    session_hash = get_token_hash(credentials) if credentials else None
    browser = request.cookies.get(BROWSER_COOKIE, "")
    if not TOKEN_PATTERN.fullmatch(browser):
        browser = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    now = int(time.time())
    with database.write() as connection:
        if session_hash:
            require_link_account(connection, session_hash)
        connection.execute("DELETE FROM google_login_challenges WHERE expires_at <= ?", (now,))
        connection.execute(
            """
            INSERT INTO google_login_challenges (nonce_hash, browser_hash, session_hash, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (token_hash(nonce), token_hash(browser), session_hash, now + CHALLENGE_TTL),
        )
    response.set_cookie(
        BROWSER_COOKIE, browser, max_age=CHALLENGE_TTL, path="/api/auth/google",
        secure=settings.origin.startswith("https://"), httponly=True, samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"nonce": nonce}


def verify_google_credential(credential: str, client_id: str) -> Mapping[str, object]:
    with HttpSession() as session:
        google_request = partial(google_requests.Request(session), timeout=5, allow_redirects=False)
        return id_token.verify_oauth2_token(credential, google_request, audience=client_id)


def google_subject(
    data: GoogleCredential, request: Request, database: Database, settings: GoogleSettings,
    session_hash: str | None = None,
) -> str:
    browser = request.cookies.get(BROWSER_COOKIE, "")
    if not TOKEN_PATTERN.fullmatch(browser):
        raise HTTPException(400, "La solicitud de Google venció. Intenta de nuevo.")
    with database.write() as connection:
        consumed = connection.execute(
            """
            DELETE FROM google_login_challenges
             WHERE nonce_hash = ? AND browser_hash = ? AND session_hash IS ? AND expires_at > ?
            """,
            (token_hash(data.nonce), token_hash(browser), session_hash, int(time.time())),
        ).rowcount
    if not consumed:
        raise HTTPException(400, "La solicitud de Google venció o ya se usó. Intenta de nuevo.")
    try:
        claims = verify_google_credential(data.credential.get_secret_value(), settings.client_id)
    except TransportError:
        raise HTTPException(503, "Google no está disponible. Intenta de nuevo o usa tu contraseña.") from None
    except (ValueError, GoogleAuthError):
        raise HTTPException(400, "No se pudo verificar la identidad de Google.") from None
    nonce = claims.get("nonce")
    subject = claims.get("sub")
    if (
        not isinstance(nonce, str) or not TOKEN_PATTERN.fullmatch(nonce)
        or not hmac.compare_digest(nonce, data.nonce)
        or not isinstance(subject, str) or not subject.isascii() or not 1 <= len(subject) <= 255
        or claims.get("azp", settings.client_id) != settings.client_id
    ):
        raise HTTPException(400, "No se pudo verificar la identidad de Google.")
    return subject


@router.post("/login")
def google_login(
    data: GoogleCredential, request: Request, response: Response, database: Db, settings: GoogleRequest,
) -> Session:
    subject = google_subject(data, request, database, settings)
    with database.write() as connection:
        row = connection.execute(
            """
            SELECT u.id, u.email, u.full_name, u.role
              FROM google_identities g JOIN users u ON g.user_id = u.id
             WHERE g.subject = ?
            """,
            (subject,),
        ).fetchone()
        if row is None:
            raise unauthorized("Inicia sesión con tu contraseña y vincula Google desde tu billetera.")
        if row["role"] != "USER":
            raise HTTPException(403, "Para acceder como administrador, inicia sesión con tu contraseña.")
        session = issue_session(connection, User.model_validate(dict(row)), method="GOOGLE")
    response.headers["Cache-Control"] = "no-store"
    return session


@router.post("/link", status_code=204)
def google_link(
    data: GoogleLink, request: Request, database: Db, pepper: Pepper, hashed: TokenHash,
    settings: GoogleRequest,
) -> Response:
    with database.read() as connection:
        account = require_link_account(connection, hashed)
    if not verify_password(data.password, pepper, account["password_hash"]):
        raise HTTPException(400, "Contraseña incorrecta.")
    subject = google_subject(data, request, database, settings, hashed)
    with database.write() as connection:
        current = require_link_account(connection, hashed)
        if (current["id"], current["password_hash"]) != (account["id"], account["password_hash"]):
            raise HTTPException(400, "La confirmación venció. Intenta de nuevo.")
        result = connection.execute(
            "INSERT INTO google_identities (subject, user_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
            (subject, current["id"]),
        )
        if not result.rowcount and connection.execute(
            "SELECT 1 FROM google_identities WHERE subject = ? AND user_id = ?",
            (subject, current["id"]),
        ).fetchone() is None:
            raise HTTPException(409, "Esa vinculación con Google ya está en uso.")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
