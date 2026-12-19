import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.services.analytics import (
    CSV_COLUMNS,
    _csv_cell,
    _money,
    render_documents_csv,
)


class CsvCellTests(unittest.TestCase):
    def test_formula_prefixes_are_neutralized(self):
        for value in (
            "=HYPERLINK(\"http://evil.example\")",
            "+cmd|calc",
            "-2+3",
            "@SUM(A1:A2)",
            "\t=1+1",
            "\r=1+1",
        ):
            with self.subTest(value=value):
                self.assertEqual(_csv_cell(value), "'" + value)

    def test_plain_text_numbers_and_none_are_preserved(self):
        self.assertEqual(_csv_cell(None), "")
        self.assertEqual(_csv_cell(12.5), 12.5)
        self.assertEqual(_csv_cell("Atelier Lumiere"), "Atelier Lumiere")
        self.assertEqual(_csv_cell("Facture - 2026"), "Facture - 2026")

    def test_money_handles_none_and_rounds(self):
        self.assertIsNone(_money(None))
        self.assertIsNone(_money("12"))
        self.assertEqual(_money(12.345), 12.35)


class CsvRenderingTests(unittest.TestCase):
    def test_render_documents_csv_has_headers_and_safe_values(self):
        row = SimpleNamespace(
            id=uuid4(),
            filename="facture.csv",
            document_type="invoice",
            language="fr",
            status="processed",
            validation_status="validated",
            classification_confidence=0.91,
            structured_data={
                "document_number": "FAC-1",
                "issue_date": "2026-03-12",
                "due_date": "2026-04-12",
                "currency": "EUR",
                "vendor": "=evil()",
                "customer": "Horizon",
                "subtotal": 100.0,
                "tax_amount": 20.0,
                "total_amount": 120.0,
                "line_items": [{"description": "A"}, {"description": "B"}],
            },
            extraction_warnings=[{"code": "missing_currency"}],
            created_at=datetime(2026, 3, 12, tzinfo=timezone.utc),
            processed_at=None,
        )

        rendered = render_documents_csv([row])
        lines = rendered.strip().split("\r\n")

        self.assertEqual(lines[0], ",".join(CSV_COLUMNS))
        self.assertIn("'=evil()", lines[1])
        self.assertIn("FAC-1", lines[1])
        self.assertIn(",2,1,", lines[1])
        self.assertEqual(len(lines), 2)

    def test_render_documents_csv_handles_missing_structured_data(self):
        row = SimpleNamespace(
            id=uuid4(),
            filename="scan.pdf",
            document_type="other",
            language=None,
            status="failed",
            validation_status="unvalidated",
            classification_confidence=None,
            structured_data=None,
            extraction_warnings=None,
            created_at=datetime(2026, 3, 12, tzinfo=timezone.utc),
            processed_at=None,
        )

        rendered = render_documents_csv([row])
        values = rendered.strip().split("\r\n")[1].split(",")

        self.assertEqual(len(values), len(CSV_COLUMNS))
        self.assertEqual(values[3], "")
        self.assertEqual(values[12], "")


if __name__ == "__main__":
    unittest.main()
