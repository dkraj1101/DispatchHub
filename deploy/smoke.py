"""Check service readiness and unauthenticated API protections without writes."""
import argparse
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    args = parser.parse_args()

    def status(url):
        try:
            with urlopen(Request(url), timeout=10) as response:
                return response.status
        except HTTPError as error:
            return error.code

    for attempt in range(45):
        try:
            health = status(args.url.rstrip("/") + "/api/operations/health")
            documents = status(args.url.rstrip("/") + "/api/health")
            realm = status("http://127.0.0.1:8081/realms/dispatchhub/.well-known/openid-configuration")
            if health == 200 and documents == 200 and realm == 200:
                break
            raise RuntimeError(f"Operations HTTP {health}, document service HTTP {documents}, Keycloak realm HTTP {realm}.")
        except (OSError, RuntimeError):
            if attempt == 44:
                raise
            time.sleep(2)

    checks = [
        ("/api/auth/me", 401),
        ("/api/operations/drivers", 401),
        ("/api/copilot/customers", 401),
    ]
    for path, expected in checks:
        actual = status(args.url.rstrip("/") + path)
        if actual != expected:
            raise RuntimeError(f"{path} returned HTTP {actual}; expected HTTP {expected}.")
    print("Operations, Keycloak realm, and API authentication checks passed without database writes.")


if __name__ == "__main__":
    main()

