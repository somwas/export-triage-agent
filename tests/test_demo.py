import unittest

from support_investigator.demo import decision_review, demonstrate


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

    def test_replays_the_real_wait_and_the_receipt_regression_before_and_after(self):
        wait, before, after = (run for _, _, run in decision_review())
        self.assertEqual(wait.decision.action, "wait")
        self.assertIn("02:30 UTC", wait.decision.note)
        self.assertEqual(wait.trace[-1].source, "model")
        self.assertEqual(before.decision.action, "escalate")
        self.assertEqual(after.decision.action, "confirm_delivery")
        self.assertIn("R1", after.decision.references)
        self.assertEqual(after.trace[:-1], before.trace)
        self.assertEqual(after.trace[-1].source, "guard")
