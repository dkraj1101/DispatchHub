"""Authentication for private service-to-service API routes."""
import hmac
import os

from fastapi import Header, HTTPException


def require_internal_service(x_service_token: str = Header(default="")):
    expected = os.getenv("SERVICE_TOKEN", "")
    if not expected:
        raise HTTPException(503, "Internal service authentication is not configured.")
    if not hmac.compare_digest(x_service_token, expected):
        raise HTTPException(401, "Internal service authentication failed.")
