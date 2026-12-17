import unittest

from app.services.idempotency import normalize_idempotency_key


class IdempotencyKeyTests(unittest.TestCase):
    def test_missing_or_blank_key_is_none(self) -> None:
        self.assertIsNone(normalize_idempotency_key(None))
        self.assertIsNone(normalize_idempotency_key("   "))

    def test_valid_key_is_trimmed(self) -> None:
        self.assertEqual(
            normalize_idempotency_key("  upload-2026:abc.1_2  "),
            "upload-2026:abc.1_2",
        )

    def test_common_uuid_key_is_valid(self) -> None:
        key = "123e4567-e89b-12d3-a456-426614174000"

        self.assertEqual(normalize_idempotency_key(key), key)

    def test_invalid_characters_are_rejected(self) -> None:
        for value in (
            "has space",
            "semi;colon",
            "slash/inside",
            "newline\ninjection",
            "-leading-dash",
            "x" * 201,
        ):
            with self.subTest(value=value[:30]):
                with self.assertRaises(ValueError):
                    normalize_idempotency_key(value)

    def test_200_character_key_is_valid(self) -> None:
        key = "a" * 200

        self.assertEqual(normalize_idempotency_key(key), key)


if __name__ == "__main__":
    unittest.main()
