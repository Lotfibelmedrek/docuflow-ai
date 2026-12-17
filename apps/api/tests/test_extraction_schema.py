
import unittest
from datetime import date

from pydantic import ValidationError

from app.schemas.document_extraction import (
    ContractFields,
    InvoiceFields,
    normalize_structured_data,
    parse_date,
    parse_money,
)


class ParsingTests(unittest.TestCase):
    def test_parse_date_iso(self) -> None:
        self.assertEqual(parse_date("2026-12-15"), date(2026, 12, 15))

    def test_parse_date_day_first(self) -> None:
        self.assertEqual(parse_date("15/12/2026"), date(2026, 12, 15))

    def test_parse_date_month_name_english(self) -> None:
        self.assertEqual(
            parse_date("15 December 2026"),
            date(2026, 12, 15),
        )

    def test_parse_date_month_name_french(self) -> None:
        self.assertEqual(
            parse_date("15 décembre 2026"),
            date(2026, 12, 15),
        )

    def test_parse_date_rejects_garbage(self) -> None:
        with self.assertRaises(ValueError):
            parse_date("next Tuesday")

    def test_parse_money_with_spaces_and_comma(self) -> None:
        self.assertEqual(parse_money("1 200,00"), 1200.0)

    def test_parse_money_with_symbol_and_code(self) -> None:
        self.assertEqual(parse_money("€1,250.50"), 1250.5)
        self.assertEqual(parse_money("EUR 42,5"), 42.5)

    def test_parse_money_with_non_breaking_space(self) -> None:
        self.assertEqual(parse_money("1\u202f250,50\u00a0€"), 1250.5)

    def test_parse_money_rejects_text(self) -> None:
        with self.assertRaises(ValueError):
            parse_money("about one hundred")

    def test_parse_money_rejects_negative_for_schema_fields(self) -> None:
        with self.assertRaises(ValidationError):
            InvoiceFields(total_amount=-10)


class SchemaTests(unittest.TestCase):
    def test_invoice_normalizes_values(self) -> None:
        normalized, _warnings = normalize_structured_data(
            "invoice",
            {
                "document_number": " FA-1 ",
                "issue_date": "15/12/2026",
                "currency": "eur",
                "subtotal": "1 000,00",
                "tax_amount": "200,00",
                "total_amount": "1 200,00",
                "line_items": [
                    {
                        "description": "Service",
                        "quantity": "1",
                        "unit_price": "1000",
                        "line_total": "1000",
                    }
                ],
            },
        )

        self.assertEqual(normalized["document_number"], "FA-1")
        self.assertEqual(normalized["issue_date"], "2026-12-15")
        self.assertEqual(normalized["currency"], "EUR")
        self.assertEqual(normalized["total_amount"], 1200.0)
        self.assertEqual(
            normalized["line_items"][0]["line_total"],
            1000.0,
        )

    def test_invoice_rejects_unknown_field(self) -> None:
        with self.assertRaises(ValidationError):
            InvoiceFields(total_amount=10, surprise="value")

    def test_invoice_rejects_unsupported_currency(self) -> None:
        with self.assertRaises(ValidationError):
            InvoiceFields(total_amount=10, currency="XYZ")

    def test_invoice_rejects_out_of_range_tax_rate(self) -> None:
        with self.assertRaises(ValidationError):
            InvoiceFields(tax_rate=150)

    def test_contract_accepts_parties(self) -> None:
        model = ContractFields(
            effective_date="01/02/2027",
            parties=[{"name": "ACME"}],
        )

        self.assertEqual(model.effective_date, date(2027, 2, 1))
        self.assertEqual(model.parties[0].name, "ACME")

    def test_none_values_are_not_invented(self) -> None:
        normalized, warnings = normalize_structured_data(
            "invoice",
            {"total_amount": "100", "currency": "EUR"},
        )

        self.assertEqual(normalized, {"total_amount": 100.0, "currency": "EUR"})
        # total present, currency present, no other warning expected.
        self.assertEqual(warnings, [])


class ValidationFindingTests(unittest.TestCase):
    def test_matching_subtotal_and_tax_has_no_mismatch(self) -> None:
        _normalized, warnings = normalize_structured_data(
            "invoice",
            {
                "subtotal": 1000,
                "tax_amount": 200,
                "total_amount": 1200,
                "currency": "EUR",
            },
        )

        self.assertEqual(
            [w["code"] for w in warnings],
            [],
        )

    def test_amount_mismatch_is_flagged(self) -> None:
        _normalized, warnings = normalize_structured_data(
            "invoice",
            {
                "subtotal": 1000,
                "tax_amount": 200,
                "total_amount": 1300,
                "currency": "EUR",
            },
        )

        self.assertIn("amount_mismatch", [w["code"] for w in warnings])

    def test_line_items_mismatch_is_flagged(self) -> None:
        _normalized, warnings = normalize_structured_data(
            "invoice",
            {
                "subtotal": 1000,
                "total_amount": 1000,
                "currency": "EUR",
                "line_items": [
                    {"description": "A", "line_total": 400},
                    {"description": "B", "line_total": 500},
                ],
            },
        )

        self.assertIn(
            "line_items_total_mismatch",
            [w["code"] for w in warnings],
        )

    def test_date_order_is_flagged(self) -> None:
        _normalized, warnings = normalize_structured_data(
            "invoice",
            {
                "issue_date": "20/12/2026",
                "due_date": "10/12/2026",
                "total_amount": 100,
                "currency": "EUR",
            },
        )

        self.assertIn("date_order", [w["code"] for w in warnings])

    def test_missing_currency_is_flagged(self) -> None:
        _normalized, warnings = normalize_structured_data(
            "invoice",
            {"total_amount": 100},
        )

        codes = [w["code"] for w in warnings]
        self.assertIn("missing_currency", codes)

    def test_missing_total_is_flagged_for_invoice(self) -> None:
        _normalized, warnings = normalize_structured_data(
            "invoice",
            {"vendor": "ACME"},
        )

        self.assertIn("missing_total_amount", [w["code"] for w in warnings])

    def test_findings_are_warnings_not_exceptions(self) -> None:
        _normalized, warnings = normalize_structured_data(
            "invoice",
            {
                "subtotal": 100,
                "tax_amount": 20,
                "total_amount": 999,
                "currency": "EUR",
            },
        )

        self.assertTrue(all(w["severity"] == "warning" for w in warnings))


if __name__ == "__main__":
    unittest.main()
