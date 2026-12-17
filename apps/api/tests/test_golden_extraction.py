import json
import unittest
from pathlib import Path

from app.services.document_intelligence import (
    analyze_document_deterministic,
)

GOLDEN_DIR = Path(__file__).parent / "fixtures" / "golden"


def _same_value(left, right) -> bool:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right)) < 1e-6

    return left == right


def _same_fields(predicted: dict, expected: dict) -> bool:
    if set(predicted) != set(expected):
        return False

    return all(
        _same_value(predicted[field], value)
        for field, value in expected.items()
    )


class GoldenExtractionTests(unittest.TestCase):
    """Golden FR/EN/AR documents with per-field precision/recall report."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.expected = json.loads(
            (GOLDEN_DIR / "expected.json").read_text(encoding="utf-8")
        )
        cls.analyses = {}

        for filename in sorted(cls.expected):
            text = (GOLDEN_DIR / filename).read_text(encoding="utf-8")
            cls.analyses[filename] = analyze_document_deterministic(
                filename,
                text,
            )

    def test_classification_and_language_match_golden(self) -> None:
        for filename, expected in self.expected.items():
            analysis = self.analyses[filename]

            with self.subTest(filename=filename):
                self.assertEqual(
                    analysis.document_type,
                    expected["document_type"],
                )
                self.assertEqual(analysis.language, expected["language"])

    def test_extracted_fields_match_golden_exactly(self) -> None:
        for filename, expected in self.expected.items():
            analysis = self.analyses[filename]

            with self.subTest(filename=filename):
                self.assertTrue(
                    _same_fields(
                        analysis.structured_data,
                        expected["fields"],
                    ),
                    f"{filename}: predicted {analysis.structured_data!r} "
                    f"!= expected {expected['fields']!r}",
                )

    def test_per_field_precision_and_recall_report(self) -> None:
        field_names = sorted(
            {
                field
                for expected in self.expected.values()
                for field in expected["fields"]
            }
        )
        counts = {
            field: {"tp": 0, "fp": 0, "fn": 0}
            for field in field_names
        }

        for filename, expected in self.expected.items():
            predicted = self.analyses[filename].structured_data
            gold = expected["fields"]

            for field in field_names:
                gold_present = field in gold
                predicted_present = field in predicted
                match = (
                    gold_present
                    and predicted_present
                    and _same_value(predicted[field], gold[field])
                )

                if match:
                    counts[field]["tp"] += 1
                else:
                    if predicted_present:
                        counts[field]["fp"] += 1
                    if gold_present:
                        counts[field]["fn"] += 1

        report_lines = []
        total = {"tp": 0, "fp": 0, "fn": 0}

        for field in field_names:
            tp = counts[field]["tp"]
            fp = counts[field]["fp"]
            fn = counts[field]["fn"]
            precision = tp / (tp + fp) if tp + fp else 1.0
            recall = tp / (tp + fn) if tp + fn else 1.0
            report_lines.append(
                f"{field}: precision={precision:.3f} "
                f"recall={recall:.3f} (tp={tp} fp={fp} fn={fn})"
            )

            for key in total:
                total[key] += counts[field][key]

        overall_precision = (
            total["tp"] / (total["tp"] + total["fp"])
            if total["tp"] + total["fp"]
            else 1.0
        )
        overall_recall = (
            total["tp"] / (total["tp"] + total["fn"])
            if total["tp"] + total["fn"]
            else 1.0
        )
        report_lines.append(
            f"overall: precision={overall_precision:.3f} "
            f"recall={overall_recall:.3f} "
            f"(tp={total['tp']} fp={total['fp']} fn={total['fn']})"
        )
        report = "\n".join(report_lines)

        print("\nGolden extraction per-field metrics:\n" + report)

        self.assertEqual(total["fp"], 0, report)
        self.assertEqual(total["fn"], 0, report)
        self.assertGreaterEqual(overall_precision, 0.9, report)
        self.assertGreaterEqual(overall_recall, 0.9, report)


if __name__ == "__main__":
    unittest.main()
