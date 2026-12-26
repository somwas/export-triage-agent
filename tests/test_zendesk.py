import base64
import hmac
import json
import unittest

import httpx

from support_investigator.retry_case import case_time
from support_investigator.zendesk import HelpdeskError, Zendesk, verify_signature


class ZendeskContractTests(unittest.TestCase):
    def adapter(self, handle):
        adapter = Zendesk("sandbox", "engineer@example.com", "test", transport=httpx.MockTransport(handle))
        self.addCleanup(adapter.close)
        return adapter

    def test_private_comment_updates_only_the_verified_ticket_version(self):
        def handle(request):
            self.assertEqual(request.url.path, "/api/v2/tickets/42.json")
            if request.method == "GET":
                return httpx.Response(200, json={"ticket": {"organization_id": 712, "updated_at": "version-1"}})
            self.assertEqual(request.method, "PUT")
            self.assertEqual(json.loads(request.content), {"ticket": {
                "safe_update": True, "updated_stamp": "version-1",
                "comment": {"public": False, "body": "Agent note"},
            }})
            return httpx.Response(200, json={"ticket": {"id": 42}})

        self.assertIsNone(self.adapter(handle).post_private(42, 712, "Agent note"))

    def test_mismatched_organization_blocks_write(self):
        def handle(request):
            self.assertEqual(request.method, "GET")
            return httpx.Response(200, json={"ticket": {"organization_id": 999}})

        with self.assertRaisesRegex(HelpdeskError, "organization"):
            self.adapter(handle).post_private(42, 712, "Agent note")

    def test_reconciliation_follows_cursor_and_only_accepts_a_private_marker(self):
        marker = "[export-triage:test]"

        def handle(request):
            if request.url.path.endswith("/tickets/42.json"):
                return httpx.Response(200, json={"ticket": {"organization_id": 712}})
            self.assertEqual(request.url.path, "/api/v2/tickets/42/comments.json")
            if request.url.params.get("page[after]") is None:
                return httpx.Response(200, json={
                    "comments": [{"id": 1, "public": True, "body": "Public\n" + marker}],
                    "meta": {"has_more": True, "after_cursor": "next"},
                })
            self.assertEqual(request.url.params["page[after]"], "next")
            return httpx.Response(200, json={
                "comments": [{"id": 8, "public": False, "body": "Private\n" + marker}],
                "meta": {"has_more": False},
            })

        self.assertEqual(self.adapter(handle).find_private(42, 712, marker), 8)

    def test_expired_signature_and_tampered_body_are_rejected(self):
        timestamp = case_time("02:06").isoformat()
        body = b'{"ticket_id":42}'
        signature = base64.b64encode(hmac.digest(b"test", timestamp.encode() + body, "sha256")).decode()
        self.assertTrue(verify_signature(b"test", timestamp, signature, body, case_time("02:06")))
        self.assertFalse(verify_signature(b"test", timestamp, signature, body, case_time("02:12")))
        self.assertFalse(verify_signature(b"test", timestamp, signature, b'{}', case_time("02:06")))
