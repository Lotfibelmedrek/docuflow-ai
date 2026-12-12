
import unittest

from app.core.tokens import generate_token, hash_token


class TokenTests(unittest.TestCase):
    def test_generated_tokens_are_unique_and_long(self) -> None:
        first = generate_token()
        second = generate_token()

        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(first), 60)
        self.assertGreaterEqual(len(second), 60)

    def test_hash_is_deterministic_and_hex_encoded(self) -> None:
        token = generate_token()

        first_hash = hash_token(token)
        second_hash = hash_token(token)

        self.assertEqual(first_hash, second_hash)
        self.assertEqual(len(first_hash), 64)
        int(first_hash, 16)

    def test_different_tokens_produce_different_hashes(self) -> None:
        self.assertNotEqual(
            hash_token(generate_token()),
            hash_token(generate_token()),
        )


if __name__ == "__main__":
    unittest.main()
