"""Keycloak access-token validation and database-backed role resolution."""
import os
from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import APIRouter, Depends, Header, HTTPException
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientError, PyJWTError

from database import connect

router = APIRouter(prefix="/api/auth")


@dataclass(frozen=True)
class AuthUser:
    id: int
    subject: str
    email: str
    role: str
    driver_id: int | None
    name: str
    phone: str
    age: int | None


@lru_cache(maxsize=2)
def jwks_client(url: str) -> PyJWKClient:
    return PyJWKClient(url, cache_keys=True, cache_jwk_set=True, lifespan=300)


def _verified_claims(token: str) -> dict:
    issuer = os.getenv("OIDC_ISSUER", "").rstrip("/")
    jwks_url = os.getenv("OIDC_JWKS_URL", "")
    audience = os.getenv("OIDC_AUDIENCE", "")
    if not issuer or not jwks_url or not audience:
        raise HTTPException(503, "OIDC authentication is not configured.")
    try:
        signing_key = jwks_client(jwks_url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=audience,
            issuer=issuer,
            options={"require": ["exp", "iat", "sub", "email"]},
        )
    except (PyJWKClientError, PyJWTError, OSError) as error:
        raise HTTPException(401, "Sign in again to continue.") from error
    if claims.get("email_verified") is not True:
        raise HTTPException(403, "Use a verified email address to access DispatchHub.")
    return claims


def _email(value: object) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _profile_age(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 130:
        return value
    return None


def _as_user(row) -> AuthUser:
    return AuthUser(
        id=row["id"],
        subject=row["oidc_subject"],
        email=row["email"],
        role=row["role"],
        driver_id=row["driver_id"],
        name=row["name"],
        phone=row["phone"],
        age=row["age"],
    )


def resolve_user(claims: dict) -> AuthUser:
    subject = claims.get("sub")
    email = _email(claims.get("email"))
    if not isinstance(subject, str) or not subject or not email:
        raise HTTPException(401, "The identity provider did not return a valid user profile.")

    name = str(claims.get("name") or claims.get("preferred_username") or email).strip()
    phone = str(claims.get("phone_number") or "").strip()
    age = _profile_age(claims.get("age"))
    dispatcher_email = _email(os.getenv("DISPATCHER_EMAIL"))
    if not dispatcher_email:
        raise HTTPException(503, "Set DISPATCHER_EMAIL to bootstrap the dispatcher account.")

    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (email,))
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (subject,))
        subject_owner = db.execute("SELECT email FROM app_users WHERE oidc_subject=%s", (subject,)).fetchone()
        if subject_owner and subject_owner["email"] != email:
            raise HTTPException(403, "This identity is already linked to a different email address.")
        if email == dispatcher_email:
            driver = db.execute("SELECT id FROM drivers WHERE lower(email)= %s", (email,)).fetchone()
            if driver:
                raise HTTPException(409, "The dispatcher email is already assigned to a driver.")
            row = db.execute("""INSERT INTO app_users(oidc_subject,email,role,driver_id,name,phone,age)
                                VALUES (%s,%s,'dispatcher',NULL,%s,%s,%s)
                                ON CONFLICT(email) DO UPDATE
                                SET oidc_subject=EXCLUDED.oidc_subject,name=EXCLUDED.name,
                                    phone=CASE WHEN EXCLUDED.phone='' THEN app_users.phone ELSE EXCLUDED.phone END,
                                    age=COALESCE(EXCLUDED.age,app_users.age),updated_at=now()
                                WHERE app_users.role='dispatcher'
                                RETURNING *""", (subject,email,name,phone,age)).fetchone()
            if not row:
                raise HTTPException(403, "This account is not authorized as a dispatcher.")
            return _as_user(row)

        driver = db.execute("""SELECT id,name,phone,email,age,active FROM drivers
                               WHERE lower(email)=%s FOR UPDATE""", (email,)).fetchone()
        if not driver or not driver["active"]:
            raise HTTPException(403, "This verified account is not linked to an active driver.")
        existing = db.execute("SELECT * FROM app_users WHERE email=%s FOR UPDATE", (email,)).fetchone()
        if existing and (existing["role"] != "driver" or existing["driver_id"] != driver["id"]):
            raise HTTPException(403, "This account is linked to a different DispatchHub role.")
        row = db.execute("""INSERT INTO app_users(oidc_subject,email,role,driver_id,name,phone,age)
                            VALUES (%s,%s,'driver',%s,%s,%s,%s)
                            ON CONFLICT(email) DO UPDATE
                            SET oidc_subject=EXCLUDED.oidc_subject,name=EXCLUDED.name,
                                phone=EXCLUDED.phone,age=EXCLUDED.age,updated_at=now()
                            WHERE app_users.role='driver' AND app_users.driver_id=EXCLUDED.driver_id
                            RETURNING *""",
                         (subject,email,driver["id"],driver["name"],driver["phone"],driver["age"])).fetchone()
        if not row:
            raise HTTPException(403, "This account is not linked to the active driver profile.")
        return _as_user(row)


def current_user(authorization: str = Header(default="")) -> AuthUser:
    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token.strip():
        raise HTTPException(401, "Sign in to continue.")
    return resolve_user(_verified_claims(token.strip()))


def require_dispatcher(user: AuthUser = Depends(current_user)) -> AuthUser:
    if user.role != "dispatcher":
        raise HTTPException(403, "Dispatcher access is required.")
    return user


def require_driver(user: AuthUser = Depends(current_user)) -> AuthUser:
    if user.role != "driver" or user.driver_id is None:
        raise HTTPException(403, "Driver access is required.")
    return user


@router.get("/me")
def me(user: AuthUser = Depends(current_user)):
    return {
        "id": user.id, "email": user.email, "role": user.role,
        "driver_id": user.driver_id, "name": user.name, "phone": user.phone, "age": user.age,
    }


@router.get("/users")
def users(_user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        return db.execute("""SELECT 'driver:'||d.id AS id,'driver' AS role,d.name,d.email,d.phone,d.age,
                                    d.active,(u.id IS NOT NULL) AS registered
                             FROM drivers d LEFT JOIN app_users u ON u.driver_id=d.id
                             UNION ALL
                             SELECT 'user:'||u.id AS id,u.role,u.name,u.email,u.phone,u.age,true,true
                             FROM app_users u WHERE u.role='dispatcher'
                             ORDER BY role,name""").fetchall()
