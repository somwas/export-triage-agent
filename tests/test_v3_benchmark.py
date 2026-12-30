import unittest

from support_investigator.heldout import tools_at_cutoff
from support_investigator.hybrid_benchmark import v3_cases


class V3BenchmarkTests(unittest.TestCase):
    def test_paired_cases_keep_foreign_and_late_evidence_out_of_scope(self):
        by_id = {case["id"]: (case, rubric) for case, rubric in v3_cases()}
        for positive, negative, reference in (("V01", "V02", "RC4"), ("V03", "V04", "RB"), ("V12", "V11", "NR")):
            with self.subTest(pair=(positive, negative)):
                accepted, rubric = by_id[positive]
                withheld, _ = by_id[negative]
                self.assertEqual(accepted["family"], withheld["family"])
                self.assertIn(reference, rubric["required"])
                self.assertIn(reference, {record.reference for record in tools_at_cutoff(accepted).records})
                self.assertNotIn(reference, {record.reference for record in tools_at_cutoff(withheld).records})
