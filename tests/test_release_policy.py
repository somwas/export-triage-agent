import json
import unittest
from dataclasses import replace
from unittest.mock import Mock

from support_investigator.agent import ToolCall, investigate
from support_investigator.baseline import decide
from support_investigator.decision_contract import decode_proposal, eligible_actions
from support_investigator.evidence import FixtureTools, materialize
from support_investigator.heldout import evaluate_decision, tools_at_cutoff
from support_investigator.hybrid_benchmark import v3_cases
from support_investigator.replay import DeliveryIssue, Job, active_retry


class ReleasePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {case["id"]: (case, rubric) for case, rubric in v3_cases()}

    def test_v11_write_block_wins_and_v12_visible_receipt_still_confirms(self):
        for case_id in ("V11", "V12"):
            with self.subTest(case=case_id):
                case, rubric = self.cases[case_id]
                tools = tools_at_cutoff(case)
                evidence = materialize(tools)
                self.assertEqual(evaluate_decision(decide(evidence, tools.cutoff), rubric, evidence), ([], []))
                model = Mock(side_effect=AssertionError("The typed evidence resolves this case"))
                run = investigate(case["ticket"], tools, model, hybrid=True)
                self.assertEqual(evaluate_decision(run.decision, rubric, run.evidence), ([], []))
                self.assertIsNone(run.decision.deadline)
                self.assertNotIn("wait", eligible_actions(evidence, tools.cutoff))
                model.assert_not_called()

    def test_v11_validator_rejects_wait_but_ignores_out_of_scope_blocks(self):
        case, _ = self.cases["V11"]
        tools = tools_at_cutoff(case)
        evidence = materialize(tools)
        wait = json.dumps({"action": "wait", "references": ["N4"]})
        with self.assertRaisesRegex(ValueError, "active retry"):
            decode_proposal(wait, evidence, tools.cutoff)
        foreign = tuple(replace(r, account="Other") if isinstance(r, DeliveryIssue) else r for r in evidence)
        self.assertEqual(active_retry(foreign, "N3", tools.cutoff).reference, "N4")

    def test_v07_and_v08_close_on_the_first_authoritative_receipt_lookup(self):
        for case_id, job in (("V07", "C17"), ("V08", "C19")):
            with self.subTest(case=case_id):
                case, rubric = self.cases[case_id]
                tools = tools_at_cutoff(case)
                lookup = ToolCall("get_delivery_receipt", job)
                model = Mock(side_effect=[lookup, TimeoutError()])
                hybrid = investigate(case["ticket"], tools, model, hybrid=True)
                self.assertEqual(evaluate_decision(hybrid.decision, rubric, hybrid.evidence), ([], []))
                model.assert_called_once()
                self.assertEqual(hybrid.trace[-1].call, lookup)
                self.assertEqual(hybrid.decision_source, "guard")
                rules = investigate(case["ticket"], tools, None, rules_only=True)
                self.assertEqual(evaluate_decision(rules.decision, rubric, rules.evidence), ([], []))
                self.assertEqual(rules.trace[-1].call, lookup)

    def test_v09_and_v10_use_authoritative_catalog_labels_as_choices(self):
        labels = {"B3": "APAC consolidated invoice export", "B4": "EMEA consolidated invoice export"}
        for case_id in ("V09", "V10"):
            with self.subTest(case=case_id):
                case, rubric = self.cases[case_id]
                tools = tools_at_cutoff(case)
                records = tuple(replace(r, label=labels[r.reference]) if isinstance(r, Job) else r
                                for r in tools.records)
                run = investigate(case["ticket"], FixtureTools(records, tools.account, tools.cutoff),
                                  None, rules_only=True)
                self.assertEqual(evaluate_decision(run.decision, rubric, run.evidence), ([], []))
                if case_id == "V10":
                    self.assertIn("APAC consolidated invoice export", run.decision.note)
                    self.assertIn("EMEA consolidated invoice export", run.decision.note)
                    self.assertEqual(len(run.trace), 1)
