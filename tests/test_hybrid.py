import json
import unittest
from unittest.mock import Mock

from support_investigator.agent import ToolCall, investigate
from support_investigator.evidence import FixtureTools
from support_investigator.heldout import evaluate_decision, tools_at_cutoff
from support_investigator.quality_benchmark import development_cases
from support_investigator.replay import DeliveryIssue, Job, Retry
from support_investigator.retry_case import case_time


def proposal(action, *references):
    return json.dumps({"action": action, "references": references})


class HybridTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {case["id"]: (case, rubric) for case, rubric in development_cases()}

    def run_case(self, case_id, model, **limits):
        case, _ = self.cases[case_id]
        return investigate(case["ticket"], tools_at_cutoff(case), model, hybrid=True, **limits)

    def test_typed_outcomes_use_rules_without_calling_the_model(self):
        for case_id in ("Q01", "Q02", "Q03", "Q11", "Q12"):
            with self.subTest(case=case_id):
                no_model = Mock(side_effect=AssertionError("Decisive evidence requires no model call"))
                run = self.run_case(case_id, no_model)
                _, rubric = self.cases[case_id]
                no_model.assert_not_called()
                self.assertEqual(run.decision_source, "rules")
                self.assertEqual(evaluate_decision(run.decision, rubric, run.evidence), ([], []))
                self.assertLessEqual(len(run.trace), 3)

    def test_model_selects_a_followup_for_an_explicit_job_among_multiple_matches(self):
        model = Mock(side_effect=[
            ToolCall("get_delivery_receipt", "J1"),
            proposal("confirm_delivery", "R1"),
        ])
        run = self.run_case("H06", model)
        self.assertEqual(run.decision.action, "confirm_delivery")
        self.assertEqual(run.decision_source, "guard")
        model.assert_called_once()
        self.assertEqual(run.trace[-1].source, "model")
        self.assertEqual(run.trace[-1].call, ToolCall("get_delivery_receipt", "J1"))
        self.assertEqual(len(model.call_args_list[0].args[3]), 1)

    def test_receipt_for_an_unidentified_job_does_not_authorize_confirmation(self):
        model = Mock(side_effect=[
            ToolCall("get_delivery_receipt", "K7"),
            proposal("confirm_delivery", "R1"),
        ])
        run = self.run_case("Q05", model)
        self.assertEqual(run.decision.action, "escalate")
        self.assertEqual(run.stop_reason, "ambiguous_job")
        self.assertEqual(run.decision_source, "handoff")

    def test_receipt_for_the_decoy_cannot_resolve_an_explicit_job(self):
        case, _ = self.cases["Q06"]
        model = Mock(side_effect=[
            ToolCall("get_delivery_receipt", "K7"),
            proposal("confirm_delivery", "R1"),
        ])
        run = investigate("I need weekly batch K8.", tools_at_cutoff(case), model, hybrid=True)
        self.assertEqual(run.stop_reason, "invalid_decision")
        self.assertEqual(run.decision_source, "handoff")

    def test_a_later_access_denial_invalidates_pending_retry(self):
        records = (
            Job("J1", "Atlas", case_time("02:03"), "CSV generated", "Finance"),
            Retry("P1", "Atlas", case_time("02:04"), "Retry scheduled", "J1", case_time("02:19")),
            DeliveryIssue("A1", "Atlas", case_time("02:05"), "Destination rejected access", "J1", "access_denied"),
        )
        model = Mock(side_effect=AssertionError("The access denial resolves this case"))
        run = investigate("What should we do?", FixtureTools(records, "Atlas", case_time("02:06")),
                          model, hybrid=True)
        model.assert_not_called()
        self.assertEqual(run.decision_source, "rules")
        self.assertEqual(run.decision.action, "check_access")
        self.assertEqual([step.source for step in run.trace], ["prefetch", "rules", "rules"])

    def test_budget_failure_before_the_receipt_hands_off_without_the_model(self):
        no_model = Mock(side_effect=AssertionError("The investigation is already out of reads"))
        run = self.run_case("Q03", no_model, max_lookups=1)
        self.assertEqual(run.stop_reason, "tool_budget")
        self.assertEqual(run.decision_source, "handoff")
        self.assertEqual(len(run.trace), 1)
        no_model.assert_not_called()
