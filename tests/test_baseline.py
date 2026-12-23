import unittest

from support_investigator.baseline import investigate


class CasebookTests(unittest.TestCase):
    def test_five_decision_points(self):
        examples = [
            ("schedule", "02:06", "confirm_schedule", {"JQ1", "S14"}),
            ("retry", "02:06", "wait", {"E17", "A1", "A2"}),
            ("retry", "02:10", "confirm_delivery", {"R8"}),
            ("missing", "02:10", "escalate", {"E17", "A1", "A2"}),
            ("ambiguous", "02:06", "clarify", {"E31", "E32"}),
        ]
        for scenario, time, action, citations in examples:
            with self.subTest(scenario=scenario, time=time):
                decision = investigate(scenario, time)
                self.assertEqual(decision.action, action)
                self.assertTrue(citations.issubset(decision.references))

    def test_expired_schedule_search(self):
        self.assertEqual(investigate("schedule", "03:00").action, "refresh")

    def test_unknown_outcome_has_bounded_wait(self):
        self.assertEqual(investigate("missing", "02:09:59").deadline.strftime("%H:%M"), "02:10")
        self.assertIsNone(investigate("missing", "02:10").deadline)
