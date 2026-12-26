import unittest

from support_investigator.demo import demonstrate


class HiringDemoTests(unittest.TestCase):
    def test_replays_two_supported_paths_and_the_recorded_guard_failure(self):
        receipt, ambiguity, failure = (run for _, run in demonstrate())
        self.assertEqual(receipt.decision.action, "confirm_delivery")
        self.assertIn("R7", receipt.decision.references)
        self.assertEqual(ambiguity.decision.action, "clarify")
        self.assertEqual(set(ambiguity.decision.references), {"E31", "E32"})
        self.assertEqual(failure.stop_reason, "invalid_decision")
        self.assertEqual(failure.decision.action, "escalate")
        self.assertIsNone(failure.decision.deadline)
        self.assertIn("A2", failure.decision.references)
