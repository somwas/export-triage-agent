import base64
import hmac
import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch
from uuid import uuid4

from support_investigator.retry_case import case_time


@unittest.skipUnless(os.getenv("TRIAGE_TEST_DSN"), "set TRIAGE_TEST_DSN for the local helpdesk integration")
class HelpdeskFlowTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from support_investigator.helpdesk import Dispatcher, Publisher, initialize_helpdesk
        from support_investigator.service import create_app
        from support_investigator.storage import create_export, deliver, initialize
        from support_investigator.waiting import WaitingWorker, initialize_waiting
        from test_waiting import connect, wait_model

        self.schema = "helpdesk_test_" + uuid4().hex
        self.db = connect(self.schema)
        self.addCleanup(self.db.close)
        self.db.execute(f"CREATE SCHEMA {self.schema}")
        self.addCleanup(self.db.execute, f"DROP SCHEMA {self.schema} CASCADE")
        initialize(self.db)
        initialize_waiting(self.db)
        initialize_helpdesk(self.db)
        create_export(self.db, "Atlas", "E17", "Finance", case_time("02:04"), [["id"], ["15"]])
        deliver(self.db, "Atlas", "E17", "A1", "timeout", case_time("02:05"), retry_at=case_time("02:10"))
        self.now = case_time("02:06")
        self.secret = b"test-signing-key"
        self.client = TestClient(create_app(
            lambda: connect(self.schema), self.secret, {712: "Atlas"}, now=lambda: self.now
        ))
        self.worker = WaitingWorker(self.db, wait_model, now=lambda: self.now)
        self.dispatcher = Dispatcher(self.worker)
        self.provider = Mock()
        self.publisher = Publisher(self.db, self.provider, now=lambda: self.now)

    def webhook(self, *, valid=True, organization=712, event="ticket_created", **extra):
        body = json.dumps(dict(event=event, ticket_id=42, organization_id=organization,
                               description=extra.pop("description", "Last night's scheduled export never arrived."),
                               **extra)).encode()
        timestamp = self.now.isoformat()
        signature = base64.b64encode(hmac.digest(self.secret, timestamp.encode() + body, "sha256")).decode()
        return self.client.post("/webhooks/zendesk", content=body, headers={
            "X-Zendesk-Webhook-Signature": signature if valid else "wrong",
            "X-Zendesk-Webhook-Signature-Timestamp": timestamp,
        })

    def test_signed_intake_is_durable_and_deduplicated(self):
        self.assertEqual(self.webhook(valid=False).status_code, 401)
        self.assertEqual(self.webhook(organization=999).status_code, 403)
        self.assertEqual(self.webhook(event="ticket_updated").status_code, 202)
        self.assertEqual(self.db.execute("SELECT count(*) FROM investigation_cases").fetchone()[0], 0)
        self.assertEqual(self.webhook().status_code, 202)
        self.assertEqual(self.webhook().status_code, 202)
        self.assertEqual(self.db.execute("SELECT account,status FROM investigation_cases").fetchall(),
                         [("Atlas", "queued")])
        self.dispatcher.tick()
        self.assertEqual([r.decision.action for r in self.worker.history("Atlas", "42")], ["wait"])

    def test_lost_post_ack_reconciles_the_existing_private_note(self):
        from support_investigator.zendesk import AmbiguousWrite

        self.webhook()
        self.dispatcher.tick()
        posted = []

        def accept_then_timeout(ticket, organization, body):
            posted.append((ticket, organization, body))
            raise AmbiguousWrite("connection lost after acceptance")

        self.provider.post_private.side_effect = accept_then_timeout
        self.provider.find_private.side_effect = lambda ticket, organization, marker: (
            123 if any(body.splitlines()[-1] == marker for _, _, body in posted) else None
        )
        self.publisher.tick()
        self.publisher.tick()
        self.publisher.tick()
        self.assertEqual(self.provider.post_private.call_count, 1)
        self.assertEqual(self.db.execute("SELECT status,note_id FROM helpdesk_publications").fetchall(),
                         [("published", 123)])

    def test_inconclusive_reconciliation_never_resends(self):
        from support_investigator.zendesk import AmbiguousWrite

        self.webhook()
        self.dispatcher.tick()
        self.provider.post_private.side_effect = AmbiguousWrite("timeout")
        self.provider.find_private.return_value = None
        for minute in ("02:06", "02:07", "02:08"):
            self.now = case_time(minute)
            self.publisher.tick()
        self.assertEqual(self.provider.post_private.call_count, 1)
        self.assertEqual(self.db.execute("SELECT status FROM helpdesk_publications").fetchone()[0], "reconcile")

    def test_delivery_event_supersedes_an_unpublished_wait(self):
        from support_investigator.storage import deliver

        self.webhook()
        self.dispatcher.tick()
        deliver(self.db, "Atlas", "E17", "A2", "success", case_time("02:10"))
        self.now = case_time("02:10")
        self.dispatcher.tick()
        self.provider.post_private.return_value = 123
        self.publisher.tick()
        self.publisher.tick()
        self.assertEqual(self.provider.post_private.call_count, 1)
        self.assertIn("E17/A2/receipt", self.provider.post_private.call_args.args[2])
        history = self.worker.history("Atlas", "42")
        self.assertEqual([r.decision.action for r in history], ["wait", "confirm_delivery"])
        self.assertTrue(history[-1].trigger.startswith("delivery:"))

    def test_unresolved_wait_is_dispatched_at_its_deadline(self):
        self.webhook()
        self.dispatcher.tick()
        self.now = case_time("02:10")
        self.dispatcher.tick()
        last = self.worker.history("Atlas", "42")[-1]
        self.assertEqual((last.trigger, last.decision.action), ("deadline", "escalate"))

    def test_publisher_crash_after_put_uses_same_marker_on_restart(self):
        import httpx

        from support_investigator.helpdesk import Publisher
        from support_investigator.zendesk import Zendesk

        self.webhook()
        self.dispatcher.tick()
        comments = []

        def handle(request):
            if request.method == "PUT":
                comment = json.loads(request.content)["ticket"]["comment"]
                comments.append({**comment, "id": 128})
                raise KeyboardInterrupt("worker killed after accepting write")
            if request.url.path.endswith("comments.json"):
                return httpx.Response(200, json={"comments": comments, "meta": {"has_more": False}})
            return httpx.Response(200, json={"ticket": {"organization_id": 712, "updated_at": "version-1"}})

        adapter = Zendesk("sandbox", "engineer@example.com", "test", transport=httpx.MockTransport(handle))
        self.addCleanup(adapter.close)
        with self.assertRaises(KeyboardInterrupt):
            Publisher(self.db, adapter, now=lambda: self.now).tick()
        self.assertEqual(self.db.execute("SELECT status FROM helpdesk_publications").fetchone()[0], "sending")
        self.now = case_time("02:07")
        Publisher(self.db, adapter, now=lambda: self.now).tick()
        self.assertEqual(len(comments), 1)
        self.assertFalse(comments[0]["public"])
        self.assertEqual(self.db.execute("SELECT status,note_id FROM helpdesk_publications").fetchall(),
                         [("published", 128)])

    def test_publisher_skips_wait_if_outcome_arrived_before_dispatch(self):
        from support_investigator.replay import Receipt
        from support_investigator.storage import insert_record

        self.webhook()
        self.dispatcher.tick()
        # As in the casebook, the receipt lands two seconds before the deadline.
        self.now = case_time("02:09:58")
        with self.db.transaction():
            insert_record(self.db, Receipt("E17/A2/receipt", "Atlas", self.now, "Finance accepted E17", "E17"))
            self.db.execute("INSERT INTO outbox VALUES ('Atlas','E17','A2','success',%s,NULL)", (self.now,))
        self.provider.post_private.return_value = 124
        self.publisher.tick()
        self.provider.post_private.assert_not_called()
        self.dispatcher.tick()
        self.publisher.tick()
        self.assertIn("E17/A2/receipt", self.provider.post_private.call_args.args[2])

    def test_clarification_reopens_same_case_and_suppresses_old_draft(self):
        from support_investigator.waiting import WaitingWorker
        from test_waiting import wait_model

        def model(ticket, cutoff, evidence, trace, timeout):
            if "Support-confirmed clarification" in ticket:
                return wait_model(ticket, cutoff, evidence, trace, timeout)
            if not trace:
                from support_investigator.agent import ToolCall

                return ToolCall("find_export_jobs")
            return '{"action":"clarify","note":"Which file did you expect?","references":["E17"],"deadline":null}'

        worker = WaitingWorker(self.db, model, now=lambda: self.now)
        dispatcher = type(self.dispatcher)(worker)
        self.webhook()
        dispatcher.tick()
        details = dict(event="ticket_clarified", comment_id=17, description="Finance export")
        self.assertEqual(self.webhook(**details).status_code, 202)
        self.assertEqual(self.webhook(**details).status_code, 202)
        self.publisher.tick()
        self.provider.post_private.assert_not_called()
        dispatcher.tick()
        history = worker.history("Atlas", "42")
        self.assertEqual([r.decision.action for r in history], ["clarify", "wait"])
        self.assertEqual(history[-1].trigger, "clarification:2")
        self.assertEqual(self.db.execute("SELECT count(*) FROM helpdesk_clarifications").fetchone()[0], 1)

    def test_event_deadline_and_two_publishers_reconcile_one_private_note(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Lock

        import httpx

        from support_investigator.helpdesk import Dispatcher, Publisher
        from support_investigator.storage import deliver
        from support_investigator.waiting import WaitingWorker
        from support_investigator.zendesk import Zendesk
        from test_waiting import connect, fail_if_model_restarts

        self.webhook()
        self.dispatcher.tick()
        self.now = case_time("02:10")
        for _ in range(2):
            deliver(self.db, "Atlas", "E17", "A2", "success", self.now)
        barrier = Barrier(2)
        comments = []
        external_lock = Lock()

        def provider(request):
            if request.method == "PUT":
                comment = json.loads(request.content)["ticket"]["comment"]
                with external_lock:
                    comments.append({**comment, "id": len(comments) + 1})
                raise httpx.ReadTimeout("response lost", request=request)
            if request.url.path.endswith("comments.json"):
                return httpx.Response(200, json={"comments": list(comments)})
            return httpx.Response(200, json={"ticket": {"organization_id": 712, "updated_at": "stamp"}})

        def race(from_event):
            with connect(self.schema) as db:
                worker = WaitingWorker(db, fail_if_model_restarts, now=lambda: self.now)
                barrier.wait(timeout=10)
                if from_event:
                    Dispatcher(worker).tick()
                else:
                    worker.on_deadline("Atlas", "42")
                adapter = Zendesk("sandbox", "engineer@example.com", "test",
                                  transport=httpx.MockTransport(provider))
                try:
                    Publisher(db, adapter, now=lambda: self.now).tick()
                finally:
                    adapter.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(race, [False, True]))
        adapter = Zendesk("sandbox", "engineer@example.com", "test", transport=httpx.MockTransport(provider))
        self.addCleanup(adapter.close)
        Publisher(self.db, adapter, now=lambda: self.now).tick()
        self.assertEqual(len(comments), 1)
        self.assertFalse(comments[0]["public"])
        self.assertEqual(self.db.execute("SELECT status,note_id FROM helpdesk_publications").fetchall(),
                         [("published", 1)])
        self.assertEqual([r.decision.action for r in self.worker.history("Atlas", "42")],
                         ["wait", "confirm_delivery"])

    def test_streaming_dispatcher_preserves_deadline_recovery(self):
        from support_investigator.helpdesk import Dispatcher
        from support_investigator.storage import deliver

        self.webhook()
        dispatcher = Dispatcher(self.worker, poll_delivery=False)
        dispatcher.tick()
        self.now = case_time("02:10")
        deliver(self.db, "Atlas", "E17", "A2", "success", self.now)
        dispatcher.tick()
        last = self.worker.history("Atlas", "42")[-1]
        self.assertEqual((last.trigger, last.decision.action), ("deadline", "confirm_delivery"))

    def test_cancellation_suppresses_a_previously_valid_wait_note(self):
        from support_investigator.replay import RetryDisposition
        from support_investigator.storage import insert_record

        self.webhook()
        self.dispatcher.tick()
        self.now = case_time("02:07")
        insert_record(self.db, RetryDisposition("stop", "Atlas", self.now, "Retry canceled",
                                                "E17", "E17/A1/retry", "canceled"))
        self.publisher.tick()
        self.provider.post_private.assert_not_called()
        self.assertEqual(self.db.execute("SELECT status FROM helpdesk_publications").fetchone()[0], "superseded")

    def test_access_block_supersedes_queued_wait_and_checkpoint_recovers(self):
        from support_investigator.helpdesk import Dispatcher
        from support_investigator.replay import DeliveryIssue
        from support_investigator.storage import insert_record
        from support_investigator.waiting import WaitingWorker

        worker = WaitingWorker(self.db, None, rules_only=True, now=lambda: self.now)
        dispatcher = Dispatcher(worker)
        self.assertEqual(self.webhook().status_code, 202)
        dispatcher.tick()
        self.assertEqual(worker.history("Atlas", "42")[0].decision.action, "wait")
        self.now = case_time("02:07")
        insert_record(self.db, DeliveryIssue("policy", "Atlas", self.now, "Write grant revoked",
                                             "E17", "access_denied"))
        self.publisher.tick()
        self.provider.post_private.assert_not_called()

        self.now = case_time("02:10")
        dispatcher.tick()
        self.provider.post_private.return_value = 123
        self.publisher.tick()
        self.publisher.tick()
        self.provider.post_private.assert_called_once()
        self.assertIn("check access", self.provider.post_private.call_args.args[2])
        self.assertEqual([r.decision.action for r in worker.history("Atlas", "42")], ["wait", "check_access"])
        self.assertEqual(worker.history("Atlas", "42")[-1].decision.references, ("policy",))

    def test_default_dispatch_command_uses_rules_with_no_model_configured(self):
        from psycopg.conninfo import make_conninfo

        from support_investigator.service import main
        from support_investigator.storage import create_export, deliver

        self.now = datetime.now(timezone.utc)
        create_export(self.db, "Atlas", "TODAY", "Finance", self.now, [["id"]], label="Reconciliation audit")
        deliver(self.db, "Atlas", "TODAY", "A1", "success", self.now)
        self.assertEqual(self.webhook(description="Was the Reconciliation audit accepted?").status_code, 202)

        dsn = make_conninfo(os.environ["TRIAGE_TEST_DSN"], options=f"-c search_path={self.schema}")
        with (patch("sys.argv", ["service", "dispatch"]), patch("logging.basicConfig"),
              patch.dict(os.environ, {"TRIAGE_DSN": dsn}, clear=True),
              patch("support_investigator.service.time", Mock(sleep=Mock(side_effect=StopIteration)))):
            with self.assertRaises(StopIteration):
                main()

        review = self.worker.history("Atlas", "42")
        self.assertEqual(len(review), 1)
        self.assertEqual(review[0].decision.action, "confirm_delivery")
        self.assertIn("TODAY/A1/receipt", review[0].decision.references)
