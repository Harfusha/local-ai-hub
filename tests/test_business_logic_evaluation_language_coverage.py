"""Unreviewed cases retain their language and never become scored negatives."""
import unittest

from local_ai_hub.business_logic_evaluation import score_business_logic_cases


def reviewed(case_id, language):
    return {
        "case_id": case_id, "language": language,
        "label_reviewed": True, "mapping_reviewed": True,
        "gold_ids": ["gold"], "prediction_ids": ["prediction"],
        "matches": [{"gold_id": "gold", "prediction_id": "prediction"}],
    }


class BusinessLogicReviewCoverageTests(unittest.TestCase):
    def test_entirely_unreviewed_language_is_reported_with_unknown_quality(self):
        rows = [reviewed("en-reviewed", "en"),
                {"case_id": "cs-label-pending", "language": "cs", "label_reviewed": False},
                {"case_id": "cs-mapping-pending", "language": "cs",
                 "label_reviewed": True, "mapping_reviewed": False}]
        result = score_business_logic_cases(rows)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["unscored_cases"], 2)
        self.assertEqual(result["overall"]["cases"], 1)
        self.assertEqual(result["overall"]["precision"], 1.0)
        self.assertEqual(result["overall"]["recall"], 1.0)
        self.assertEqual(set(result["by_language"]), {"cs", "en"})
        cs = result["by_language"]["cs"]
        self.assertEqual(cs["cases"], 0)
        self.assertEqual(cs["unscored_cases"], 2)
        self.assertIsNone(cs["precision"])
        self.assertIsNone(cs["recall"])
        self.assertEqual(result["by_language"]["en"]["unscored_cases"], 0)

    def test_mixed_reviewed_and_pending_rows_do_not_dilute_language_metrics(self):
        rows = [reviewed("en-reviewed", "en"), reviewed("cs-reviewed", "cs"),
                {"case_id": "cs-pending", "language": "cs",
                 "label_reviewed": True, "mapping_reviewed": False}]
        result = score_business_logic_cases(rows)
        cs = result["by_language"]["cs"]
        self.assertEqual(cs["cases"], 1)
        self.assertIn("unscored_cases", cs)
        self.assertEqual(cs["unscored_cases"], 1)
        self.assertEqual(cs["precision"], 1.0)
        self.assertEqual(cs["recall"], 1.0)
        self.assertEqual(sum(row["unscored_cases"] for row in result["by_language"].values()),
                         result["unscored_cases"])

    def test_all_pending_languages_remain_visible_without_quality_claims(self):
        result = score_business_logic_cases([
            {"case_id": "cs-unreviewed", "language": "cs"},
            {"case_id": "en-unreviewed", "language": "en"},
        ])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["overall"]["cases"], 0)
        self.assertIsNone(result["overall"]["precision"])
        self.assertIsNone(result["overall"]["recall"])
        self.assertEqual(set(result["by_language"]), {"cs", "en"})
        for row in result["by_language"].values():
            self.assertEqual(row["cases"], 0)
            self.assertEqual(row["unscored_cases"], 1)
            self.assertIsNone(row["precision"])
            self.assertIsNone(row["recall"])

    def test_reviewed_only_language_retains_scored_quality_and_no_unscored_cases(self):
        result = score_business_logic_cases([reviewed("en-reviewed", "en")])
        self.assertEqual(result["status"], "scored")
        self.assertEqual(result["unscored_cases"], 0)
        self.assertIn("unscored_cases", result["by_language"]["en"])
        self.assertEqual(result["by_language"]["en"]["unscored_cases"], 0)
        self.assertEqual(result["by_language"]["en"]["precision"], 1.0)

    def test_duplicate_identity_is_rejected_even_when_one_case_is_pending(self):
        with self.assertRaises(ValueError):
            score_business_logic_cases([reviewed("same", "cs"),
                                        {"case_id": "same", "language": "cs"}])
