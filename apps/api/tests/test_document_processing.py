import asyncio
import io
import time
import unittest
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

try:
    import pymupdf
except ImportError:  # pragma: no cover - environment without PyMuPDF
    pymupdf = None

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover - environment without Pillow
    Image = None

from app.api.v1.documents import serialize_document
from app.models.document import Document
from app.core.config import settings
from app.services.document_processing import (
    MAX_IMAGE_DIMENSION,
    ProcessingLimitError,
    attach_field_provenance,
    extract_document_text,
    extract_image_text,
    extract_pdf_text,
    load_and_extract_document,
    processing_error_message,
)
from app.services.document_intelligence import (
    analyze_document_deterministic,
)


def _text_image_bytes(text: str) -> bytes:
    image = Image.new("RGB", (1000, 240), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=56)
    draw.text((30, 80), text, fill="black", font=font)

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class PdfExtractionTests(unittest.TestCase):
    def setUp(self):
        if pymupdf is None:
            self.skipTest("PyMuPDF is not installed")

    def test_native_text_pdf_is_extracted_without_ocr(self):
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text(
            (72, 100),
            "Facture numero 2026-0042 pour un montant de 1500 EUR",
        )
        content = doc.tobytes()
        doc.close()

        result = extract_pdf_text(content)

        self.assertEqual(result.page_count, 1)
        self.assertEqual(result.method, "native")
        self.assertIn("Facture numero 2026-0042", result.text)

    def test_scanned_pdf_falls_back_to_ocr(self):
        if Image is None:
            self.skipTest("Pillow is not installed")

        image_bytes = _text_image_bytes("DocuFlow Invoice 2026")

        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_image(
            pymupdf.Rect(72, 72, 540, 240),
            stream=image_bytes,
        )
        content = doc.tobytes()
        doc.close()

        result = extract_pdf_text(content)

        self.assertEqual(result.method, "ocr")
        self.assertIn("DocuFlow", result.text)

    def test_field_provenance_records_page_and_bbox(self):
        doc = pymupdf.open()
        first = doc.new_page()
        first.insert_text((72, 100), "FACTURE N° FA-2026-900")
        second = doc.new_page()
        second.insert_text((72, 100), "Total TTC: 1 200,00 EUR")
        content = doc.tobytes()
        doc.close()

        result = extract_pdf_text(content)
        analysis = analyze_document_deterministic(
            "facture-2026.pdf",
            result.text,
        )

        attach_field_provenance(
            analysis,
            result.pages,
            content,
            "application/pdf",
        )

        number = analysis.field_metadata["document_number"]
        total = analysis.field_metadata["total_amount"]

        self.assertEqual(number["page"], 1)
        self.assertEqual(total["page"], 2)
        self.assertEqual(len(number["bbox"]), 4)
        self.assertLess(number["bbox"][0], number["bbox"][2])
        self.assertLess(number["bbox"][1], number["bbox"][3])
        self.assertEqual(len(result.pages), 2)


class ImageOcrTests(unittest.TestCase):
    def setUp(self):
        if Image is None:
            self.skipTest("Pillow is not installed")

        try:
            import rapidocr_onnxruntime  # noqa: F401
        except ImportError:
            self.skipTest("RapidOCR is not installed")

    def test_image_text_is_recognized(self):
        content = _text_image_bytes("Bonjour OCR 1234")

        text = extract_image_text(content)

        self.assertIn("1234", text)


class ProcessingLimitTests(unittest.TestCase):
    def setUp(self):
        if pymupdf is None:
            self.skipTest("PyMuPDF is not installed")

    def test_pdf_over_page_limit_fails_cleanly(self):
        doc = pymupdf.open()

        for _ in range(settings.pdf_max_pages + 1):
            doc.new_page()

        content = doc.tobytes()
        doc.close()

        with self.assertRaises(ProcessingLimitError) as context:
            extract_pdf_text(content)

        self.assertIn(f"{settings.pdf_max_pages}-page limit", str(context.exception))

    def test_oversized_pdf_page_is_rejected_before_rendering(self):
        doc = pymupdf.open()
        doc.new_page(width=6000, height=6000)
        content = doc.tobytes()
        doc.close()

        with self.assertRaises(ProcessingLimitError) as context:
            extract_pdf_text(content)

        self.assertIn("OCR size limit", str(context.exception))

    def test_oversized_image_is_rejected_before_ocr(self):
        if Image is None:
            self.skipTest("Pillow is not installed")

        image = Image.new("L", (MAX_IMAGE_DIMENSION + 1, 8), color=255)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")

        with self.assertRaises(ProcessingLimitError):
            extract_image_text(buffer.getvalue())


class ExtractionTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_extraction_times_out(self):
        def slow_extract(*args, **kwargs):
            time.sleep(0.4)
            raise AssertionError("should have timed out first")

        with (
            patch(
                "app.services.document_processing._download_document_bytes",
                return_value=b"data",
            ),
            patch(
                "app.services.document_processing.extract_document_text",
                side_effect=slow_extract,
            ),
        ):
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(
                    load_and_extract_document(
                        "org/doc.pdf",
                        "application/pdf",
                    ),
                    timeout=0.05,
                )

    async def test_error_messages_are_presentable(self):
        self.assertEqual(
            processing_error_message(ProcessingLimitError("PDF too large")),
            "PDF too large",
        )
        self.assertIn(
            "time limit",
            processing_error_message(asyncio.TimeoutError()),
        )
        self.assertIn(
            "ValueError",
            processing_error_message(ValueError("bad input")),
        )


class DispatchTests(unittest.TestCase):
    def test_unsupported_content_type_raises(self):
        with self.assertRaises(ValueError):
            extract_document_text(b"hello", "text/plain")


class SerializeDocumentTests(unittest.TestCase):
    def test_processing_fields_are_serialized(self):
        document = Document(
            id=uuid.uuid4(),
            organization_id=uuid.uuid4(),
            uploaded_by=uuid.uuid4(),
            filename="invoice.pdf",
            storage_key="org/doc.pdf",
            content_type="application/pdf",
            file_size=1024,
            status="processed",
            page_count=3,
            word_count=42,
            extraction_method="native",
            extracted_text="hello world " * 40,
            processing_error=None,
            processed_at=datetime.now(timezone.utc),
            created_at=datetime.now(timezone.utc),
        )

        payload = serialize_document(document)

        self.assertEqual(payload["page_count"], 3)
        self.assertEqual(payload["word_count"], 42)
        self.assertEqual(payload["extraction_method"], "native")
        self.assertTrue(payload["text_preview"].startswith("hello world"))
        self.assertIsNotNone(payload["processed_at"])


if __name__ == "__main__":
    unittest.main()
