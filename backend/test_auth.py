import unittest
from unittest.mock import patch

from fastapi import HTTPException

import auth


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


if __name__ == "__main__":
    unittest.main()
