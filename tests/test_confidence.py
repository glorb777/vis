import unittest

from elibrary.confidence import evaluate_confidence


class ConfidenceTests(unittest.TestCase):
    def test_requested_four_scores(self):
        cases = [
            ("none", "none", 0, "not_found"),
            ("full", "none", 25, "review"),
            ("none", "linked_pgniu", 25, "review"),
            ("initials", "linked_pgniu", 50, "review"),
            ("full", "linked_pgniu", 100, "confirmed"),
            ("author_id", "linked_pgniu", 100, "confirmed"),
            ("full", "other", 25, "review"),
        ]
        for name, affiliation, score, status in cases:
            with self.subTest(name=name, affiliation=affiliation):
                result = evaluate_confidence(name_level=name, affiliation_level=affiliation)
                self.assertEqual((result["score"], result["status"]), (score, status))
                self.assertTrue(result["category"])
                self.assertTrue(result["explanation"])

    def test_unlinked_university_is_never_confirmation(self):
        for name in ["none", "initials", "full", "author_id"]:
            result = evaluate_confidence(name_level=name, affiliation_level="unlinked_pgniu")
            self.assertEqual((result["score"], result["status"]), (25, "review"))
            self.assertIn("связь", result["explanation"])

    def test_network_failure_never_becomes_zero_even_if_no_evidence(self):
        for name in ["none", "initials", "full", "author_id"]:
            for affiliation in ["none", "unlinked_pgniu", "linked_pgniu", "other", "unknown"]:
                result = evaluate_confidence(name_level=name, affiliation_level=affiliation, data_available=False)
                self.assertIsNone(result["score"])
                self.assertEqual(result["status"], "insufficient")

    def test_unknown_affiliation_is_not_an_absence(self):
        result = evaluate_confidence(name_level="full", affiliation_level="unknown")
        self.assertIsNone(result["score"])
        self.assertEqual(result["status"], "insufficient")

    def test_every_supported_combination_uses_only_requested_scores(self):
        for name in ["none", "initials", "full", "author_id"]:
            for affiliation in ["none", "unlinked_pgniu", "linked_pgniu", "other", "unknown"]:
                result = evaluate_confidence(name_level=name, affiliation_level=affiliation)
                self.assertIn(result["score"], {None, 0, 25, 50, 100})
                if result["score"] in {25, 50}:
                    self.assertEqual(result["status"], "review")

    def test_invalid_values_are_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_confidence(name_level="typo", affiliation_level="none")
        with self.assertRaises(ValueError):
            evaluate_confidence(name_level="none", affiliation_level="blocked")
