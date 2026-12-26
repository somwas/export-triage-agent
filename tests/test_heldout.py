import json
import unittest

from support_investigator.baseline import Decision
from support_investigator.evidence import materialize
from support_investigator.heldout import METHODS, evaluate_decision, load_cases, tools_at_cutoff, validate_rows
from support_investigator.single_call import build_request


class HeldoutProtocolTests(unittest.TestCase):
    def test_frozen_cases_keep_grader_and_future_or_foreign_evidence_out_of_inputs(self):
        cases = load_cases()
        self.assertEqual(len(cases), 30)
        for case, key in cases:
            with self.subTest(case=case["id"]):
                tools = tools_at_cutoff(case)
                records = materialize(tools)
                payload = json.loads(build_request("test", records, tools.cutoff, ticket=case["ticket"])["input"])
                self.assertEqual(set(payload), {"ticket", "as_of", "evidence"})
                self.assertNotIn(key["review"], str(payload))
                self.assertTrue(all(r.account == "Atlas" and r.visible_at <= tools.cutoff for r in records))

    def test_visibility_grader_detects_unknown_citation_even_with_allowed_action(self):
        case, key = load_cases()[0]
        tools = tools_at_cutoff(case)
        errors, _ = evaluate_decision(Decision("confirm_schedule", "Use the schedule", ("Q1", "S1", "R99")),
                                     key, materialize(tools))
        self.assertEqual(errors, ["unknown citation"])

    def test_denominator_check_rejects_missing_method_and_duplicate_rows(self):
        row = {"id": "H01", **dict.fromkeys(METHODS, {})}
        validate_rows([row], ["H01"])
        with self.assertRaisesRegex(ValueError, "denominator"):
            validate_rows([row, row], ["H01"])
        del row["fixed"]
        with self.assertRaisesRegex(ValueError, "method result"):
            validate_rows([row], ["H01"])
