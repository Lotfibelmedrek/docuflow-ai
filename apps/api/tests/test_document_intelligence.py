
import unittest

from app.services.document_intelligence import (
    analyze_document,
    analyze_document_deterministic,
    classify_document,
    detect_language,
    extract_structured_fields,
    locate_field_occurrences,
)


INVOICE_TEXT = """FACTURE N° FA-2026-001
Fournisseur: ACME SARL
Client: Beta Corp
Date: 15/12/2026
Total TTC: 1 200,00 EUR
TVA 20%
"""


class ClassificationTests(unittest.TestCase):
    def test_french_invoice_is_classified_with_high_confidence(self) -> None:
        document_type, confidence = classify_document(
            "facture-2026.pdf",
            INVOICE_TEXT,
        )

        self.assertEqual(document_type, "invoice")
        self.assertGreaterEqual(confidence, 0.75)

    def test_purchase_order_wins_on_its_vocabulary(self) -> None:
        document_type, _confidence = classify_document(
            "bon-de-commande.pdf",
            "BON DE COMMANDE N° BC-2026-014\n"
            "Fournisseur: ACME\n"
            "Date de livraison: 20/12/2026\n"
            "Ship to: Beta Corp\n",
        )

        self.assertEqual(document_type, "purchase_order")

    def test_contract_wins_on_clause_vocabulary(self) -> None:
        document_type, _confidence = classify_document(
            "contrat.pdf",
            "CONTRAT DE PRESTATION\n"
            "The parties agree to the following clauses.\n"
            "Effective date: 01/01/2027\n"
            "Signature: ________\n",
        )

        self.assertEqual(document_type, "contract")

    def test_unknown_text_falls_back_to_other(self) -> None:
        document_type, confidence = classify_document(
            "notes.pdf",
            "Lorem ipsum dolor sit amet, consectetur adipiscing elit.",
        )

        self.assertEqual(document_type, "other")
        self.assertEqual(confidence, 0.0)

    def test_empty_document_is_other(self) -> None:
        self.assertEqual(classify_document("", ""), ("other", 0.0))


class LanguageDetectionTests(unittest.TestCase):
    def test_detects_french(self) -> None:
        self.assertEqual(detect_language(INVOICE_TEXT), "fr")

    def test_detects_english(self) -> None:
        text = (
            "INVOICE\nBill To: Acme\nTotal: 1200 USD\n"
            "Payment Terms: Net 30\n"
            "This is the invoice for the customer and the supplier."
        )

        self.assertEqual(detect_language(text), "en")

    def test_detects_arabic_from_script_ratio(self) -> None:
        text = "الفاتورة المجموع المبلغ العميل الشركة التاريخ"

        self.assertEqual(detect_language(text), "ar")

    def test_empty_text_has_no_language(self) -> None:
        self.assertIsNone(detect_language("   "))


class StructuredFieldTests(unittest.TestCase):
    def test_invoice_fields_are_extracted(self) -> None:
        data = extract_structured_fields(INVOICE_TEXT, "invoice")

        self.assertEqual(data["document_number"], "FA-2026-001")
        self.assertEqual(data["issue_date"], "15/12/2026")
        self.assertEqual(data["total_amount"], 1200.0)
        self.assertEqual(data["currency"], "EUR")
        self.assertEqual(data["tax_rate"], 20.0)
        self.assertEqual(data["vendor"], "ACME SARL")
        self.assertEqual(data["customer"], "Beta Corp")

    def test_currency_symbol_before_amount(self) -> None:
        data = extract_structured_fields(
            "Facture N° F-9\nTotal: € 42,50\n",
            "invoice",
        )

        self.assertEqual(data["total_amount"], 42.5)
        self.assertEqual(data["currency"], "EUR")

    def test_missing_text_returns_no_fields(self) -> None:
        self.assertEqual(extract_structured_fields("", "invoice"), {})

    def test_text_without_fields_returns_no_fields(self) -> None:
        self.assertEqual(
            extract_structured_fields("Hello world", "other"),
            {},
        )

    def test_other_documents_skip_business_field_extraction(self) -> None:
        self.assertEqual(
            extract_structured_fields(INVOICE_TEXT, "other"),
            {},
        )

    def test_keyword_prefix_does_not_create_false_document_number(self) -> None:
        text = "Recurrent Neural Networks\nDate: 01/02/2024\n"

        self.assertNotIn(
            "document_number",
            extract_structured_fields(text, "invoice"),
        )

    def test_number_label_variants_are_supported(self) -> None:
        self.assertEqual(
            extract_structured_fields(
                "Invoice Number: INV-2026-0042\nTotal: 10 EUR\n",
                "invoice",
            )["document_number"],
            "INV-2026-0042",
        )
        self.assertEqual(
            extract_structured_fields(
                "Invoice #INV-77\nTotal: 10 EUR\n",
                "invoice",
            )["document_number"],
            "INV-77",
        )

    def test_amount_extraction_does_not_cross_line_breaks(self) -> None:
        data = extract_structured_fields(
            "Facture N° F-10\nTotal: 120,00 EUR\n01/02/2027\n",
            "invoice",
        )

        self.assertEqual(data["total_amount"], 120.0)
        self.assertEqual(data["currency"], "EUR")


class AnalysisTests(unittest.IsolatedAsyncioTestCase):
    def test_deterministic_analysis_reports_source(self) -> None:
        analysis = analyze_document_deterministic(
            "facture-2026.pdf",
            INVOICE_TEXT,
        )

        self.assertEqual(analysis.document_type, "invoice")
        self.assertEqual(analysis.language, "fr")
        self.assertEqual(analysis.source, "deterministic")
        self.assertEqual(
            analysis.to_dict()["structured_data"]["total_amount"],
            1200.0,
        )

    async def test_analysis_without_llm_uses_deterministic_result(
        self,
    ) -> None:
        analysis = await analyze_document(
            "facture-2026.pdf",
            INVOICE_TEXT,
            use_llm=False,
        )

        self.assertEqual(analysis.source, "deterministic")
        self.assertEqual(analysis.document_type, "invoice")


class ProvenanceTests(unittest.TestCase):
    def test_locates_fields_across_pages(self) -> None:
        pages = [
            "FACTURE\nFournisseur: ACME SARL\n",
            "Date: 15/12/2026\nTotal TTC: 1 200,00 EUR\nTVA 20%\n",
        ]

        found = locate_field_occurrences(
            {
                "vendor": "ACME SARL",
                "issue_date": "2026-12-15",
                "total_amount": 1200.0,
                "tax_rate": 20.0,
                "currency": "EUR",
            },
            pages,
        )

        self.assertEqual(found["vendor"], (1, "ACME SARL"))
        self.assertEqual(found["issue_date"], (2, "15/12/2026"))
        self.assertEqual(found["total_amount"], (2, "1 200,00"))
        self.assertEqual(found["currency"][0], 2)

    def test_does_not_match_number_inside_another_amount(self) -> None:
        found = locate_field_occurrences(
            {"total_amount": 200.0},
            ["Total TTC: 1 200,00 EUR"],
        )

        self.assertNotIn("total_amount", found)

    def test_does_not_match_number_inside_identifier_or_date(self) -> None:
        found = locate_field_occurrences(
            {"tax_rate": 20.0},
            ["FA-2026-555\nDate: 2026-12-20\nTVA 20%\n"],
        )

        self.assertEqual(found["tax_rate"], (1, "20"))

    def test_missing_values_return_no_match(self) -> None:
        self.assertEqual(
            locate_field_occurrences(
                {"vendor": "Unknown Corp"},
                ["Facture ACME"],
            ),
            {},
        )
        self.assertEqual(locate_field_occurrences({"vendor": "X"}, []), {})


if __name__ == "__main__":
    unittest.main()
