"""Small authenticated HTTP client for internal service APIs."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ServiceClientError(RuntimeError):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def request_json(base_url, path, payload=None, method="POST", token_env="SERVICE_TOKEN"):
    token = os.getenv(token_env, "").strip()
    if not token:
        raise RuntimeError(f"{token_env} is not configured.")
    body = None if method in {"GET", "HEAD"} and payload is None else json.dumps(payload or {}).encode("utf-8")
    headers = {"X-Service-Token": token}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(
        base_url.rstrip("/") + path,
        data=body,
        headers=headers,
        method=method,
    )
    try:
        with urlopen(request, timeout=8) as response:
            data = response.read()
    except HTTPError as error:
        try:
            result = json.loads(error.read())
        except (json.JSONDecodeError, UnicodeDecodeError):
            result = {}
        detail = result.get("detail", "Internal service request failed.")
        raise ServiceClientError(error.code, detail) from error
    except URLError as error:
        raise RuntimeError("Internal service is unavailable.") from error
    if not data:
        return None
    return json.loads(data)


def user_profile(operations_url, authorization):
    request = Request(
        operations_url.rstrip("/") + "/api/auth/me",
        headers={"Authorization": authorization},
    )
    try:
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read())
    except HTTPError as error:
        try:
            result = json.loads(error.read())
        except (json.JSONDecodeError, UnicodeDecodeError):
            result = {}
        raise ServiceClientError(
            error.code, result.get("detail", "Authentication request failed.")
        ) from error
    except (URLError, TimeoutError) as error:
        raise RuntimeError("Operations authentication service is unavailable.") from error


def dispatcher_request(path, authorization, method="GET", payload=None):
    """Forward a dispatcher credential only to the configured Operations service."""
    import os
    from fastapi import HTTPException

    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(os.getenv("OPERATIONS_API_URL", "http://operations:8000").rstrip("/")
                      + "/api/operations" + path, data=body, method=method,
                      headers={"Authorization": authorization, "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=8) as response:
            return json.load(response)
    except HTTPError as error:
        try:
            detail = json.load(error).get("detail")
        except (ValueError, AttributeError):
            detail = None
        raise HTTPException(error.code, detail if isinstance(detail, str) else "Operations rejected the request.") from error
    except (URLError, TimeoutError) as error:
        raise HTTPException(503, "Operations is unavailable.") from error
