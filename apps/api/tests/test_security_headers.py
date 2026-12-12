
import unittest

from fastapi.testclient import TestClient

from app.main import app


class SecurityHeaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_health_response_contains_security_headers(self) -> None:
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers.get("X-Content-Type-Options"),
            "nosniff",
        )
        self.assertEqual(
            response.headers.get("X-Frame-Options"),
            "DENY",
        )
        self.assertEqual(
            response.headers.get("Referrer-Policy"),
            "strict-origin-when-cross-origin",
        )
        self.assertEqual(
            response.headers.get("Content-Security-Policy"),
            "default-src 'none'",
        )

    def test_cors_allows_configured_origin(self) -> None:
        response = self.client.get(
            "/health",
            headers={"Origin": "http://localhost:3000"},
        )

        self.assertEqual(
            response.headers.get("access-control-allow-origin"),
            "http://localhost:3000",
        )

    def test_cors_rejects_unconfigured_origin(self) -> None:
        response = self.client.get(
            "/health",
            headers={"Origin": "https://evil.example"},
        )

        self.assertIsNone(
            response.headers.get("access-control-allow-origin"),
        )


if __name__ == "__main__":
    unittest.main()
