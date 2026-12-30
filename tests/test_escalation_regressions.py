import json
import unittest
from unittest.mock import Mock

from support_investigator.agent import ToolCall, investigate
from support_investigator.heldout import evaluate_decision, tools_at_cutoff
from support_investigator.quality_benchmark import development_cases


class EscalationRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {case["id"]: (case, rubric) for case, rubric in development_cases()}

    def replay(self, case_id, references, **limits):
        case, _ = self.cases[case_id]
        model = Mock(side_effect=[
            ToolCall("get_delivery_attempts", "F1"),
            json.dumps({"action": "escalate", "references": references}),
        ])
        result = investigate(case["ticket"], tools_at_cutoff(case), model, prefetch_jobs=True, **limits)
        self.assertEqual(model.call_count, 2)
        return result

    def assert_passes_rubric(self, case_id, result):
        _, rubric = self.cases[case_id]
        self.assertEqual(result.stop_reason, "decision")
        self.assertEqual(evaluate_decision(result.decision, rubric, result.evidence), ([], []))

    def test_q03_checks_the_manifest_receipt_before_escalating(self):
        run = self.replay("Q03", ["F1"])
        self.assertEqual(run.trace[-1].call, ToolCall("get_delivery_receipt", "F1"))
        self.assertEqual(run.trace[-1].references, ("R1",))
        self.assert_passes_rubric("Q03", run)
        self.assertIn("accepted the final manifest", run.decision.note)

    def test_q04_partial_acknowledgment_still_requires_a_handoff(self):
        run = self.replay("Q04", ["F1"])
        self.assertEqual(run.trace[-1].call, ToolCall("get_delivery_receipt", "F1"))
        self.assertEqual(run.trace[-1].references, ())
        self.assert_passes_rubric("Q04", run)

    def test_q02_cancellation_handoff_tells_support_what_to_verify(self):
        run = self.replay("Q02", ["F1", "C1"])
        self.assert_passes_rubric("Q02", run)
        self.assertIn("verify the next attempt", run.decision.note)
        self.assertIsNone(run.decision.deadline)

    def test_q11_access_denial_uses_the_rule_when_the_model_escalates(self):
        run = self.replay("Q11", ["F1", "A1"])
        self.assert_passes_rubric("Q11", run)
        self.assertIn("check the destination's access settings", run.decision.note)

    def test_q03_receipt_check_respects_the_tool_budget(self):
        run = self.replay("Q03", ["F1"], max_lookups=2)
        self.assertEqual(run.stop_reason, "tool_budget")
        self.assertEqual(run.decision.action, "escalate")
        self.assertEqual(len(run.trace), 2)
        self.assertNotIn("R1", run.decision.references)

    def test_q03_archived_policy_reproduces_the_missing_receipt(self):
        run = self.replay("Q03", ["F1"], verify_escalation=False)
        self.assertEqual(run.decision.action, "escalate")
        self.assertEqual(run.trace[-1].call, ToolCall("get_delivery_attempts", "F1"))
