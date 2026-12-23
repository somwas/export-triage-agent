import unittest
from dataclasses import replace

from support_investigator.baseline import SCENARIOS, fixed_bundle, investigate
from support_investigator.grading import POINTS, grade


class GradingTests(unittest.TestCase):
    def test_case_coverage(self):
        self.assertEqual(len(SCENARIOS), 12)
        self.assertEqual({p.scenario for p in POINTS}, set(SCENARIOS))

    def test_unsupported_diagnosis_fails_even_with_valid_citations(self):
        point = next(p for p in POINTS if p.scenario == "retry" and p.at == "02:06")
        evidence, _ = fixed_bundle(point.scenario, point.at)
        decision = investigate(point.scenario, point.at)
        self.assertEqual(grade(point, decision, evidence), [])
        wrong = replace(decision, note="Credentials expired. Wait for the retry.")
        self.assertIn("unsupported diagnosis", grade(point, wrong, evidence))
        self.assertIn("deadline", grade(point, replace(decision, deadline=None), evidence))
        self.assertIn("unknown citation", grade(point, replace(decision, references=("R8",)), evidence))

    def test_foreign_receipt_hidden_even_with_matching_job_id(self):
        evidence, _ = fixed_bundle("tenant", "02:06")
        self.assertFalse(any(r.account != "Atlas" or r.reference == "R99" for r in evidence))

    def test_future_records_hidden_for_every_case(self):
        for name in SCENARIOS:
            for time in ("00:00", "02:06", "02:10"):
                with self.subTest(name=name, time=time):
                    records, cutoff = fixed_bundle(name, time)
                    self.assertTrue(all(r.visible_at <= cutoff and r.account == "Atlas" for r in records))

    def test_stale_index_note_cites_coverage_cutoff(self):
        note = investigate("stale", "02:06")
        self.assertIn("JQ8", note.references)
        self.assertIn("01:30", note.note)

    def test_model_input_contains_only_the_ticket_cutoff_and_scoped_evidence(self):
        import json
        from support_investigator.single_call import build_request

        for point in POINTS:
            records, cutoff = fixed_bundle(point.scenario, point.at)
            payload = json.loads(build_request("test", records, cutoff)["input"])
            self.assertEqual(set(payload), {"ticket", "as_of", "evidence"})
            self.assertNotIn(point.review, str(payload))
