import unittest
import uuid
from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import settings
from app.core.security import (
    JWT_ALGORITHM,
    create_access_token,
    decode_access_token,
)


class AccessTokenTests(unittest.TestCase):
    def test_access_token_contains_user_and_session(self) -> None:
        user_id = uuid.uuid4()
        session_id = uuid.uuid4()

        token = create_access_token(user_id, session_id)
        payload = decode_access_token(token)

        self.assertEqual(payload["sub"], str(user_id))
        self.assertEqual(payload["sid"], str(session_id))
        self.assertEqual(payload["type"], "access")
        self.assertEqual(payload["iss"], settings.jwt_issuer)
        self.assertEqual(payload["aud"], settings.jwt_audience)

    def test_token_without_session_claim_is_rejected(self) -> None:
        now = datetime.now(timezone.utc)

        token = jwt.encode(
            {
                "sub": str(uuid.uuid4()),
                "iss": settings.jwt_issuer,
                "aud": settings.jwt_audience,
                "iat": now,
                "exp": now + timedelta(minutes=5),
                "jti": str(uuid.uuid4()),
                "type": "access",
            },
            settings.jwt_secret_key.get_secret_value(),
            algorithm=JWT_ALGORITHM,
        )

        with self.assertRaises(jwt.InvalidTokenError):
            decode_access_token(token)

    def test_non_access_token_is_rejected(self) -> None:
        now = datetime.now(timezone.utc)

        token = jwt.encode(
            {
                "sub": str(uuid.uuid4()),
                "sid": str(uuid.uuid4()),
                "iss": settings.jwt_issuer,
                "aud": settings.jwt_audience,
                "iat": now,
                "exp": now + timedelta(minutes=5),
                "jti": str(uuid.uuid4()),
                "type": "refresh",
            },
            settings.jwt_secret_key.get_secret_value(),
            algorithm=JWT_ALGORITHM,
        )

        with self.assertRaises(jwt.InvalidTokenError):
            decode_access_token(token)


if __name__ == "__main__":
    unittest.main()
