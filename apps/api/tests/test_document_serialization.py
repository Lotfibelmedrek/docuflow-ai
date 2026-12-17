
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from app.api.v1.documents import (
    GENERIC_PROCESSING_ERROR,
    content_disposition,
    serialize_document,
)


def make_document(**overrides):
    values = {
        "id": "11111111-1111-1111-1111-111111111111",
        "organization_id": "22222222-2222-2222-2222-222222222222",
        "uploaded_by": None,
        "filename": "invoice.pdf",
        "content_type": "application/pdf",
        "file_size": 1024,
        "status": "processed",
        "page_count": 2,
        "word_count": 120,
        "extraction_method": "native",
        "extracted_text": "a" * 500,
        "processing_error": None,
        "document_type": "invoice",
        "language": "fr",
        "classification_confidence": 0.87,
        "structured_data": {"document_number": "FA-2026-001"},
        "extraction_warnings": [],
        "field_metadata": {
            "document_number": {"source": "rule", "confidence": 0.85}
        },
        "validation_status": "unvalidated",
        "validated_by": None,
        "validated_at": None,
        "review_version": 0,
        "processed_at": datetime(2026, 12, 15, tzinfo=timezone.utc),
        "created_at": datetime(2026, 12, 15, tzinfo=timezone.utc),
    }
    values.update(overrides)

    return SimpleNamespace(**values)


class ProcessingErrorRedactionTests(unittest.TestCase):
    def test_error_is_redacted_by_default(self) -> None:
        document = make_document(
            status="failed",
            processing_error=(
                "ClientError: AccessDenied for key "
                "org/secret-storage-key.pdf"
            ),
        )

        payload = serialize_document(document)

        self.assertEqual(
            payload["processing_error"],
            GENERIC_PROCESSING_ERROR,
        )

    def test_administrators_receive_the_raw_error(self) -> None:
        document = make_document(
            status="failed",
            processing_error="RuntimeError: OCR engine crashed",
        )

        payload = serialize_document(
            document,
            include_error_details=True,
        )

        self.assertEqual(
            payload["processing_error"],
            "RuntimeError: OCR engine crashed",
        )

    def test_missing_error_stays_null(self) -> None:
        payload = serialize_document(make_document())

        self.assertIsNone(payload["processing_error"])

    def test_preview_is_truncated_to_300_characters(self) -> None:
        payload = serialize_document(make_document())

        self.assertEqual(len(payload["text_preview"]), 300)


class ContentDispositionTests(unittest.TestCase):
    def test_header_injection_characters_are_removed(self) -> None:
        header = content_disposition(
            'evil"; filename=bad.exe\r\nX-Injected: 1'
        )

        self.assertNotIn("\r", header)
        self.assertNotIn("\n", header)
        self.assertNotIn('evil"', header)
        self.assertTrue(header.startswith("attachment; "))
        # Exactly one filename parameter pair plus the RFC 5987 variant;
        # no injected parameter can appear outside the quoted value.
        self.assertEqual(
            header.count("attachment;"),
            1,
        )
        self.assertNotIn('"; filename="', header)

    def test_non_ascii_name_uses_rfc5987(self) -> None:
        header = content_disposition("facture-é.pdf")

        self.assertIn("filename*=UTF-8''facture-%C3%A9.pdf", header)
        self.assertIn('filename="facture-.pdf"', header)

    def test_empty_name_falls_back_to_document(self) -> None:
        self.assertIn('filename="document"', content_disposition(""))

    def test_plain_name_is_preserved(self) -> None:
        self.assertIn(
            'filename="invoice-2026.pdf"',
            content_disposition("invoice-2026.pdf"),
        )


if __name__ == "__main__":
    unittest.main()
