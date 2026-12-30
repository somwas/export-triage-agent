import json
import unittest

from support_investigator.agent import ToolCall, investigate
from support_investigator.baseline import decide
from support_investigator.decision_contract import decode_proposal
from support_investigator.evidence import FixtureTools, materialize
from support_investigator.replay import DeliveryFact, Job, Retry, RetryDisposition
from support_investigator.retry_case import case_time


class DecisionQualityTests(unittest.TestCase):
    def setUp(self):
        self.job = Job("J1", "Atlas", case_time("02:03"), "CSV generated", "Finance")
        self.retry = Retry("P1", "Atlas", case_time("02:04"), "Retry scheduled", "J1", case_time("02:30"))
        self.canceled = RetryDisposition("A2", "Atlas", case_time("02:05"), "Operator canceled P1",
                                        "J1", "P1", "canceled")
        self.cutoff = case_time("02:06")
        self.wait = json.dumps({"action": "wait", "references": ["J1", "P1"]})

    def test_h20_rules_handoff_and_model_wait_is_rejected(self):
        tools = FixtureTools((self.job, self.retry, self.canceled), "Atlas", self.cutoff)
        evidence = materialize(tools)
        self.assertIn("A2", {r.reference for r in evidence})
        self.assertEqual(decide(evidence, self.cutoff).action, "escalate")
        self.assertIn("A2", decide(evidence, self.cutoff).references)
        with self.assertRaisesRegex(ValueError, "active retry"):
            decode_proposal(self.wait, evidence, self.cutoff)

        turns = iter([ToolCall("find_export_jobs"), ToolCall("get_delivery_attempts", "J1"), self.wait])
        run = investigate("The scheduled retry was canceled.", tools, lambda *args: next(turns))
        self.assertEqual(run.stop_reason, "invalid_decision")
        self.assertEqual(run.decision.action, "escalate")

    def test_h28_renders_a_supported_next_action_from_the_retry(self):
        attempt = DeliveryFact("A1", "Atlas", case_time("02:04"), "HTTP 429", "J1")
        tools = FixtureTools((self.job, self.retry, attempt), "Atlas", self.cutoff)
        turns = iter([ToolCall("find_export_jobs"), ToolCall("get_delivery_attempts", "J1"), self.wait])
        run = investigate("The destination throttled delivery.", tools, lambda *args: next(turns))
        self.assertEqual(run.stop_reason, "decision")
        self.assertEqual(run.decision.deadline, case_time("02:30"))
        self.assertEqual(run.decision.note, "Wait for retry P1 until 02:30 UTC.")

    def test_future_status_and_foreign_evidence_stay_out_of_the_decision(self):
        from dataclasses import replace

        future = replace(self.canceled, visible_at=case_time("02:09"))
        foreign = replace(self.canceled, account="Other")
        evidence = materialize(FixtureTools((self.job, self.retry, future, foreign), "Atlas", self.cutoff))
        self.assertEqual(decode_proposal(self.wait, evidence, self.cutoff).action, "wait")

    def test_superseded_or_expired_retry_cannot_be_used(self):
        replacement = Retry("P2", "Atlas", case_time("02:05"), "Replacement retry", "J1", case_time("02:35"))
        superseded = RetryDisposition("A3", "Atlas", case_time("02:05"), "P1 replaced by P2",
                                      "J1", "P1", "superseded")
        evidence = (self.job, self.retry, replacement, superseded)
        with self.assertRaisesRegex(ValueError, "active retry"):
            decode_proposal(self.wait, evidence, self.cutoff)
        with self.assertRaisesRegex(ValueError, "active retry"):
            decode_proposal(self.wait, (self.job, self.retry), self.retry.due)

    def test_prefetch_leaves_the_followup_lookup_to_the_model(self):
        tools = FixtureTools((self.job, self.retry), "Atlas", self.cutoff)
        turns = iter([ToolCall("get_delivery_attempts", "J1"), self.wait])
        run = investigate("Which export is still pending?", tools, lambda *args: next(turns),
                          prefetch_jobs=True)
        self.assertEqual([step.call.name for step in run.trace], ["find_export_jobs", "get_delivery_attempts"])
        self.assertEqual(run.decision.action, "wait")

    def test_followup_split_and_material_evidence_are_frozen(self):
        from support_investigator.quality_benchmark import development_cases, fresh_cases
        from support_investigator.heldout import tools_at_cutoff

        fresh = fresh_cases()
        development = list(development_cases())
        original_development = {case["family"] for case, _ in development if case["id"].startswith("H")}
        self.assertEqual({case["id"] for case, _ in development if case["id"].startswith("Q")},
                         {"Q01", "Q02", "Q03", "Q04", "Q05", "Q06", "Q11", "Q12"})
        self.assertEqual(len(fresh), 18)
        for case, rubric in fresh:
            tools = tools_at_cutoff(case)
            self.assertNotIn(case["family"], original_development)
            self.assertLessEqual(set(rubric["required"]), {r.reference for r in tools.records})

    def test_compact_agent_fetches_job_evidence_before_submitting(self):
        from unittest.mock import patch

        from support_investigator.local_model import tool_model

        tools = FixtureTools((self.job, self.retry), "Atlas", self.cutoff)
        calls = 0

        def native_response(body, timeout, *, port):
            nonlocal calls
            calls += 1
            names = {tool["function"]["name"] for tool in body["tools"]}
            if calls == 1:
                self.assertNotIn("submit_decision", names)
                function = {"name": "get_delivery_attempts", "arguments": '{"job":"J1"}'}
            else:
                self.assertIn("submit_decision", names)
                function = {"name": "submit_decision", "arguments": self.wait}
            return {"choices": [{"finish_reason": "tool_calls", "message": {
                "tool_calls": [{"function": function}]
            }}]}

        with patch("support_investigator.local_model.chat", side_effect=native_response):
            run = investigate("Which export is still pending?", tools, tool_model("test", proposals=True),
                              prefetch_jobs=True)
        self.assertEqual(run.decision.note, "Wait for retry P1 until 02:30 UTC.")

    def test_model_action_menu_removes_wait_after_cancellation(self):
        from support_investigator.decision_contract import eligible_actions
        from support_investigator.local_model import proposal_tool

        self.assertIn("wait", eligible_actions((self.job, self.retry), self.cutoff))
        schema = proposal_tool((self.job, self.retry, self.canceled), self.cutoff)["parameters"]
        self.assertEqual(schema["properties"]["action"]["enum"], ["escalate"])
