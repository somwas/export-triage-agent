import json
import unittest

from support_investigator.baseline import fixed_bundle
from support_investigator.single_call import build_request, decode_response


class SingleCallTests(unittest.TestCase):
    def test_input_excludes_future_receipt_and_case_label(self):
        records, cutoff = fixed_bundle("retry", "02:06")
        body = build_request("test-model", records, cutoff)
        self.assertNotIn("R8", body["input"])
        self.assertNotIn("scenario", body["input"])
        self.assertIn("A2", body["input"])

    def test_invented_citation_is_rejected(self):
        records, cutoff = fixed_bundle("retry", "02:06")
        answer = {"action": "confirm_delivery", "note": "Delivered", "references": ["R8"], "deadline": None}
        response = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(answer)}]}]}
        with self.assertRaisesRegex(ValueError, "citation"):
            decode_response(response, records, cutoff)
        answer.update(action="wait", note="Wait for the retry", references=["A2"],
                      deadline="2025-05-12T02:10:00+00:00")
        response["output"][0]["content"][0]["text"] = json.dumps(answer)
        self.assertEqual(decode_response(response, records, cutoff).action, "wait")
