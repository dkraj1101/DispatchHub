"""Resolve user roles through the Operations service without sharing its database."""
import os

from fastapi import Header, HTTPException

from auth import AuthUser
from service_client import ServiceClientError, user_profile


def require_dispatcher(authorization: str = Header(default="")) -> AuthUser:
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Sign in to continue.")
    operations_url = os.getenv("OPERATIONS_API_URL", "http://operations:8000")
    try:
        profile = user_profile(operations_url, authorization)
    except ServiceClientError as error:
        raise HTTPException(error.status, error.detail) from error
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from error
    if profile.get("role") != "dispatcher":
        raise HTTPException(403, "Dispatcher access is required.")
    return AuthUser(
        id=profile["id"],
        subject="",
        email=profile["email"],
        role=profile["role"],
        driver_id=profile.get("driver_id"),
        name=profile.get("name", ""),
        phone=profile.get("phone", ""),
        age=profile.get("age"),
    )
