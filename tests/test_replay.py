import unittest

from support_investigator.replay import Record, snapshot
from support_investigator.retry_case import ATTEMPTS, EVENT, RECEIPT, case_time, replay


class RetryReplayTests(unittest.TestCase):
    def test_intake_cannot_observe_future_success(self):
        self.assertEqual(replay("02:06"), (ATTEMPTS, ()))

    def test_receipt_visible_at_source_before_event_arrives(self):
        for time in ("02:09:58", "02:10", "02:10:01"):
            with self.subTest(time=time):
                self.assertEqual(replay(time), ((*ATTEMPTS, RECEIPT), ()))

    def test_event_visible_at_arrival(self):
        self.assertEqual(replay("02:10:02"), ((*ATTEMPTS, RECEIPT), (EVENT,)))

    def test_missing_outcome_stays_unknown_after_deadline(self):
        self.assertEqual(replay("02:11", missing_outcome=True), (ATTEMPTS, ()))

    def test_matching_reference_from_another_account_is_hidden(self):
        other = Record("R8", "Other", case_time("02:00"), "Unrelated receipt")
        self.assertEqual(snapshot((other, RECEIPT), "Atlas", case_time("02:10")), (RECEIPT,))
