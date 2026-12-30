"""Regrade the recorded inference run offline and detect drift in replay inputs."""

from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import unittest

from support_investigator.baseline import decide, fixed_bundle
from support_investigator.grading import POINTS, grade
from support_investigator.single_call import build_request, decode_decision


class RecordedRunTests(unittest.TestCase):
    def test_every_decision_uses_the_same_reproducible_input_for_both_methods(self):
        path = Path(__file__).resolve().parents[1] / "evaluations/development-baselines.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual([(r["scenario"], r["at"]) for r in rows], [(p.scenario, p.at) for p in POINTS])
        for point, row in zip(POINTS, rows):
            with self.subTest(scenario=point.scenario, at=point.at):
                records, cutoff = fixed_bundle(point.scenario, point.at)
                request = build_request(row["model"], records, cutoff)
                digest = hashlib.sha256(request["input"].encode()).hexdigest()
                self.assertEqual(digest, row["input_sha256"])
                rules = decide(records, cutoff)
                self.assertEqual(row["rules"], json.loads(json.dumps(asdict(rules), default=str)))
                self.assertEqual(row["rules_errors"], grade(point, rules, records))
                self.assertGreater(row["output_tokens"], 0)
                if row["model_errors"] == ["Incomplete model output"]:
                    self.assertEqual(row["output_tokens"], 256)
                    self.assertNotIn("single_call", row)
                    continue
                try:
                    prediction = decode_decision(row["raw"], records, cutoff, verify_retry=False)
                except (ValueError, KeyError, TypeError) as exc:
                    self.assertEqual(row["model_errors"], [str(exc)])
                else:
                    self.assertEqual(row["model_errors"], grade(point, prediction, records))
