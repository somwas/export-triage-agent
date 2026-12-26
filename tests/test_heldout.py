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

    def test_development_family_cannot_enter_frozen_holdout(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from support_investigator.heldout import DEVELOPMENT_FAMILIES

        case, key = load_cases()[0]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "heldout-v1-cases.json").write_text(
                json.dumps([{**case, "family": next(iter(DEVELOPMENT_FAMILIES))}])
            )
            (root / "heldout-v1-rubric.json").write_text(json.dumps([key]))
            with self.assertRaisesRegex(ValueError, "crosses"):
                load_cases(root)

    def test_diagnostic_receives_exact_agent_evidence_and_no_recommendation(self):
        from unittest.mock import patch

        from support_investigator.agent import ToolCall
        from support_investigator.heldout import paired

        case, key = load_cases()[0]
        captured = []

        def record_input(model, ticket, evidence, cutoff, port):
            captured.append((ticket, tuple(record.reference for record in evidence)))
            return None, {"model_ms": 0}

        turns = iter([ToolCall("find_export_jobs"),
                      '{"action":"refresh","note":"Refresh the index.","references":["Q1"],"deadline":null}'])
        with patch("support_investigator.heldout.model_result", side_effect=record_input), \
             patch("support_investigator.heldout.tool_model", return_value=lambda *args: next(turns)):
            result = paired(case, key, "test", 18082)
        self.assertEqual(captured, [(case["ticket"], ("Q1", "S1")), (case["ticket"], ("Q1",))])
        self.assertEqual(result["agent"]["visible"], result["same_evidence"]["visible"])

    def test_recorded_summary_is_reproducible_from_the_reviewed_thirty_cases(self):
        from support_investigator.evaluation_review import summarize
        from support_investigator.heldout import ROOT

        rows = list(map(json.loads, (ROOT / "heldout-v1-results.jsonl").read_text().splitlines()))
        keys = {case["id"]: key for case, key in load_cases()}
        validate_rows(rows, keys)
        review = json.loads((ROOT / "heldout-v1-review.json").read_text())
        reviewed = summarize(rows, keys, review)
        self.assertEqual(reviewed, json.loads((ROOT / "heldout-v1-summary.json").read_text()))
        self.assertEqual({m: x["passed"] for m, x in reviewed["methods"].items()},
                         {"rules": 17, "fixed": 0, "agent": 0, "same_evidence": 0})
