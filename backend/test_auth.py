import unittest
from unittest.mock import patch

from fastapi import HTTPException

import auth
import auth_client
import service_auth


class AuthTest(unittest.TestCase):
    def test_dispatcher_guard_rejects_driver(self):
        user = auth.AuthUser(1, "subject", "driver@example.test", "driver", 8, "Driver", "", None)
        with self.assertRaises(HTTPException) as failure:
            auth.require_dispatcher(user)
        self.assertEqual(failure.exception.status_code, 403)

    def test_verified_email_is_required(self):
        token = "signed-token"
        signing_key = type("SigningKey", (), {"key": "public-key"})()
        claims = {
            "sub": "keycloak-user",
            "email": "driver@example.test",
            "email_verified": False,
        }
        with patch.dict("os.environ", {
            "OIDC_ISSUER": "https://identity.example.test/realms/dispatchhub",
            "OIDC_JWKS_URL": "https://identity.example.test/certs",
            "OIDC_AUDIENCE": "dispatchhub-api",
        }), patch.object(auth, "jwks_client") as jwks, patch.object(auth.jwt, "decode", return_value=claims):
            jwks.return_value.get_signing_key_from_jwt.return_value = signing_key
            with self.assertRaises(HTTPException) as failure:
                auth._verified_claims(token)
        self.assertEqual(failure.exception.status_code, 403)

    def test_oidc_configuration_failure_is_explicit(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(HTTPException) as failure:
                auth._verified_claims("token")
        self.assertEqual(failure.exception.status_code, 503)

    def test_documind_dispatcher_guard_uses_operations_profile(self):
        profile = {
            "id": 4,
            "email": "dispatcher@example.test",
            "role": "dispatcher",
            "driver_id": None,
            "name": "Dispatcher",
            "phone": "",
            "age": None,
        }
        with patch.object(auth_client, "user_profile", return_value=profile) as resolve:
            user = auth_client.require_dispatcher("Bearer verified-token")

        self.assertEqual(user.role, "dispatcher")
        self.assertEqual(user.id, 4)
        resolve.assert_called_once_with(
            "http://operations:8000", "Bearer verified-token"
        )

    def test_documind_dispatcher_guard_rejects_driver_profile(self):
        with patch.object(auth_client, "user_profile", return_value={"role": "driver"}):
            with self.assertRaises(HTTPException) as failure:
                auth_client.require_dispatcher("Bearer verified-token")

        self.assertEqual(failure.exception.status_code, 403)

    def test_internal_service_token_is_required_and_compared(self):
        with patch.dict("os.environ", {"SERVICE_TOKEN": "test-internal-token"}):
            with self.assertRaises(HTTPException) as failure:
                service_auth.require_internal_service("wrong-token")
            self.assertEqual(failure.exception.status_code, 401)
            self.assertIsNone(
                service_auth.require_internal_service("test-internal-token")
            )

        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(HTTPException) as failure:
                service_auth.require_internal_service("")
        self.assertEqual(failure.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
