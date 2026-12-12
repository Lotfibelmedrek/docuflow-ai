
import unittest
from unittest.mock import patch

from pydantic import SecretStr
from starlette.requests import Request

from app.api.v1.auth import client_ip
from app.core.config import settings


def make_request(
    peer: str,
    headers: dict[str, str] | None = None,
) -> Request:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in (headers or {}).items()
        ],
        "client": (peer, 12345),
        "server": ("testserver", 80),
    }

    return Request(scope)


class ClientIpTests(unittest.TestCase):
    def test_forwarded_headers_ignored_without_secret(self) -> None:
        request = make_request(
            "127.0.0.1",
            {"x-real-ip": "203.0.113.9"},
        )

        with patch.object(
            settings,
            "docuflow_proxy_secret",
            None,
        ):
            self.assertEqual(client_ip(request), "127.0.0.1")

    def test_forwarded_headers_trusted_with_secret(self) -> None:
        request = make_request(
            "127.0.0.1",
            {
                "x-real-ip": "203.0.113.9",
                "x-docuflow-proxy-secret": "test-secret",
            },
        )

        with patch.object(
            settings,
            "docuflow_proxy_secret",
            SecretStr("test-secret"),
        ):
            self.assertEqual(client_ip(request), "203.0.113.9")

    def test_wrong_secret_is_rejected(self) -> None:
        request = make_request(
            "127.0.0.1",
            {
                "x-real-ip": "203.0.113.9",
                "x-docuflow-proxy-secret": "wrong-secret",
            },
        )

        with patch.object(
            settings,
            "docuflow_proxy_secret",
            SecretStr("test-secret"),
        ):
            self.assertEqual(client_ip(request), "127.0.0.1")

    def test_public_peer_is_not_trusted(self) -> None:
        request = make_request(
            "8.8.8.8",
            {
                "x-real-ip": "203.0.113.9",
                "x-docuflow-proxy-secret": "test-secret",
            },
        )

        with patch.object(
            settings,
            "docuflow_proxy_secret",
            SecretStr("test-secret"),
        ):
            self.assertEqual(client_ip(request), "8.8.8.8")

    def test_forwarded_chain_uses_rightmost_address(self) -> None:
        request = make_request(
            "127.0.0.1",
            {
                "x-forwarded-for": (
                    "203.0.113.9, 198.51.100.4"
                ),
                "x-docuflow-proxy-secret": "test-secret",
            },
        )

        with patch.object(
            settings,
            "docuflow_proxy_secret",
            SecretStr("test-secret"),
        ):
            self.assertEqual(client_ip(request), "198.51.100.4")

    def test_invalid_forwarded_address_falls_back_to_peer(self) -> None:
        request = make_request(
            "127.0.0.1",
            {
                "x-real-ip": "not-an-ip",
                "x-forwarded-for": "also-not-an-ip",
                "x-docuflow-proxy-secret": "test-secret",
            },
        )

        with patch.object(
            settings,
            "docuflow_proxy_secret",
            SecretStr("test-secret"),
        ):
            self.assertEqual(client_ip(request), "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
