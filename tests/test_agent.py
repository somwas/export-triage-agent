import json
import unittest
from dataclasses import replace

from support_investigator.agent import ToolCall, investigate
from support_investigator.single_call import TICKET
from support_investigator.cases import SCENARIOS
from support_investigator.evidence import FixtureTools
from support_investigator.retry_case import case_time


def answer(action, references, deadline=None):
    return json.dumps(dict(action=action, note="Suggested support action.", references=references,
                           deadline=deadline))


class AgentTests(unittest.TestCase):
    def run_agent(self, scenario, model, **limits):
        tools = FixtureTools(SCENARIOS[scenario], "Atlas", case_time("02:06"))
        return investigate(TICKET, tools, model, **limits)

    def test_same_ticket_branches_using_returned_evidence(self):
        def choose(ticket, cutoff, evidence, trace, timeout):
            self.assertEqual(ticket, TICKET)
            references = {record.reference for record in evidence}
            if not trace:
                return ToolCall("find_export_jobs")
            if "JQ1" in references:
                return (answer("confirm_schedule", ["JQ1", "S14"]) if "S14" in references
                        else ToolCall("get_schedule_history"))
            if "A2" in references:
                return answer("wait", ["E17", "A1", "A2"], "2025-05-12T02:10:00+00:00")
            self.assertIn("E17", references)
            return ToolCall("get_delivery_attempts", "E17")

        schedule = self.run_agent("schedule", choose)
        retry = self.run_agent("retry", choose)
        self.assertEqual(schedule.decision.action, "confirm_schedule")
        self.assertEqual(retry.decision.action, "wait")
        self.assertEqual([s.call.name for s in schedule.trace], ["find_export_jobs", "get_schedule_history"])
        self.assertEqual([s.call.name for s in retry.trace], ["find_export_jobs", "get_delivery_attempts"])
        self.assertEqual(retry.trace[1].references, ("A2", "A1"))
        self.assertEqual(retry.stop_reason, "decision")

    def test_fifth_lookup_hands_off_with_evidence(self):
        result = self.run_agent("retry", lambda *_: ToolCall("find_export_jobs"))
        self.assertEqual(len(result.trace), 4)
        self.assertEqual(result.stop_reason, "tool_budget")
        self.assertEqual(result.decision.action, "escalate")
        self.assertEqual(set(result.decision.references), {"E17", "JQ2"})

    def test_invented_citation_cannot_enter_note(self):
        result = self.run_agent("retry", lambda *_: answer("confirm_delivery", ["R8"]))
        self.assertEqual(result.stop_reason, "invalid_decision")
        self.assertEqual(result.decision.references, ())
        self.assertEqual(result.decision.action, "escalate")

    def test_hidden_job_cannot_be_queried(self):
        result = self.run_agent("tenant", lambda *_: ToolCall("get_delivery_receipt", "E17"))
        self.assertEqual(result.stop_reason, "invalid_tool")
        self.assertEqual(result.trace, ())

    def test_wait_requires_visible_retry_deadline(self):
        turns = iter([ToolCall("find_export_jobs"), ToolCall("get_delivery_attempts", "E17"),
                      answer("wait", ["A2"], "2025-05-12T03:10:00+00:00")])
        result = self.run_agent("retry", lambda *_: next(turns))
        self.assertEqual(result.stop_reason, "invalid_decision")
        self.assertIsNone(result.decision.deadline)

    def test_backend_records_are_rechecked_before_model_sees_them(self):
        class MisconfiguredTools(FixtureTools):
            def find_export_jobs(self):
                return tuple(replace(r, account="Other") for r in super().find_export_jobs())

        tools = MisconfiguredTools(SCENARIOS["retry"], "Atlas", case_time("02:06"))
        result = investigate(TICKET, tools, lambda *_: ToolCall("find_export_jobs"))
        self.assertEqual(result.stop_reason, "invalid_evidence")
        self.assertEqual(result.evidence, ())

    def test_evidence_and_clock_have_limits(self):
        result = self.run_agent("retry", lambda *_: ToolCall("find_export_jobs"), evidence_bytes=5)
        self.assertEqual(result.stop_reason, "evidence_budget")
        self.assertEqual(result.evidence, ())
        result = self.run_agent("retry", lambda *_: ToolCall("find_export_jobs"),
                                clock=iter([0, 91]).__next__)
        self.assertEqual(result.stop_reason, "timeout")
        self.assertEqual(result.trace, ())

    def test_malformed_lookup_hands_off_without_using_the_result(self):
        class MalformedTools(FixtureTools):
            def find_export_jobs(self):
                return None

        tools = MalformedTools((), "Atlas", case_time("02:06"))
        result = investigate(TICKET, tools, lambda *_: ToolCall("find_export_jobs"))
        self.assertEqual(result.stop_reason, "invalid_evidence")
        self.assertEqual(result.evidence, ())

    def test_wait_is_rejected_after_the_agent_reads_a_success_receipt(self):
        turns = iter([ToolCall("find_export_jobs"), ToolCall("get_delivery_attempts", "E17"),
                      ToolCall("get_delivery_receipt", "E17"),
                      answer("wait", ["A2"], "2025-05-12T02:10:00+00:00")])
        tools = FixtureTools(SCENARIOS["early_event"], "Atlas", case_time("02:08"))
        result = investigate(TICKET, tools, lambda *_: next(turns))
        self.assertEqual(result.stop_reason, "invalid_decision")
        self.assertIn("R5", result.decision.references)

    def test_local_model_uses_native_calls_and_receives_scoped_lookup_choices(self):
        from unittest.mock import patch

        from support_investigator.local_model import tool_model

        def native_call(body, timeout, *, port):
            tools = {item["function"]["name"]: item["function"]["parameters"] for item in body["tools"]}
            payload = json.loads(body["messages"][-1]["content"])
            if not payload["completed_lookups"]:
                self.assertNotIn("get_delivery_attempts", tools)
                name, args = "find_export_jobs", "{}"
            elif len(payload["completed_lookups"]) == 1:
                self.assertNotIn("find_export_jobs", tools)
                jobs = tools["get_delivery_attempts"]["properties"]["job"]["enum"]
                self.assertEqual(jobs, ["E17"])
                name, args = "get_delivery_attempts", '{"job":"E17"}'
            else:
                self.assertNotIn("get_delivery_attempts", tools)
                self.assertIn("A2", body["messages"][-1]["content"])
                name, args = "submit_decision", answer("wait", ["A2"], "2025-05-12T02:10:00+00:00")
            return {"choices": [{"finish_reason": "tool_calls", "message": {
                "tool_calls": [{"function": {"name": name, "arguments": args}}]
            }}]}

        with patch("support_investigator.local_model.chat", side_effect=native_call):
            result = self.run_agent("tenant", tool_model("test"))
        self.assertEqual(result.decision.action, "wait")
        self.assertNotIn("R99", result.decision.references)

    def test_rate_limit_retry_is_bounded_and_preserves_evidence(self):
        from urllib.error import HTTPError

        calls = 0

        def limited(*args):
            nonlocal calls
            calls += 1
            if calls == 1:
                return ToolCall("find_export_jobs")
            raise HTTPError("http://127.0.0.1", 429, "rate limit", {}, None)

        run = self.run_agent("retry", limited)
        self.assertEqual(calls, 3)
        self.assertEqual(run.stop_reason, "model_error")
        self.assertIn("E17", run.decision.references)
