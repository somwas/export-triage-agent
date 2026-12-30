import json
import multiprocessing
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from support_investigator.agent import ToolCall
from support_investigator.retry_case import case_time


def wait_model(ticket, cutoff, evidence, trace, timeout):
    if not trace:
        return ToolCall("find_export_jobs")
    if len(trace) == 1:
        return ToolCall("get_delivery_attempts", "E17")
    return json.dumps({
        "action": "wait", "note": "Wait for the scheduled retry.",
        "references": ["E17", "E17/A1", "E17/A1/retry"], "deadline": case_time("02:10").isoformat(),
    })


def fail_if_model_restarts(*args):
    raise AssertionError("Resuming a persisted wait must not rerun the intake model")


def connect(schema):
    import psycopg

    return psycopg.connect(os.environ["TRIAGE_TEST_DSN"], autocommit=True,
                           options=f"-c search_path={schema} -c statement_timeout=15000")


def start_worker_then_wait(schema, signal):
    from support_investigator.waiting import WaitingWorker

    with connect(schema) as db:
        worker = WaitingWorker(db, wait_model, now=lambda: case_time("02:06"))
        signal.send(worker.start("Atlas", "ticket-1").decision.action)
        # The parent kills this process after the committed wait becomes visible.
        signal.recv()


@unittest.skipUnless(os.getenv("TRIAGE_TEST_DSN"), "set TRIAGE_TEST_DSN to a disposable PostgreSQL database")
class DurableWaitingTests(unittest.TestCase):
    def setUp(self):
        from support_investigator.storage import create_export, deliver, initialize
        from support_investigator.waiting import WaitingWorker, initialize_waiting

        self.schema = "wait_test_" + uuid4().hex
        self.db = connect(self.schema)
        self.addCleanup(self.db.close)
        self.db.execute(f"CREATE SCHEMA {self.schema}")
        self.addCleanup(self.db.execute, f"DROP SCHEMA {self.schema} CASCADE")
        initialize(self.db)
        initialize_waiting(self.db)
        create_export(self.db, "Atlas", "E17", "Finance", case_time("02:04"), [["id"], ["15"]])
        deliver(self.db, "Atlas", "E17", "A1", "timeout", case_time("02:05"), retry_at=case_time("02:10"))
        self.at = case_time("02:06")
        self.worker = WaitingWorker(self.db, wait_model, now=lambda: self.at)
        self.worker.open_case("Atlas", "ticket-1", "Last night's scheduled export never arrived.")

    def accept(self, outcome="success"):
        from support_investigator.storage import deliver

        deliver(self.db, "Atlas", "E17", "A2", outcome, case_time("02:10"))
        self.at = case_time("02:10")

    def test_hybrid_rule_wait_resumes_from_the_same_checkpoint_without_a_model(self):
        from support_investigator.waiting import WaitingWorker

        worker = WaitingWorker(self.db, fail_if_model_restarts, hybrid=True, now=lambda: self.at)
        pending = worker.start("Atlas", "ticket-1")
        self.assertEqual(pending.decision.action, "wait")
        self.assertIn("E17/A1/retry", pending.decision.references)
        thread, = self.db.execute("SELECT thread_id FROM investigation_cases WHERE case_id='ticket-1'").fetchone()
        saved = worker.graph.get_state({"configurable": {"thread_id": str(thread)}}).values
        self.assertEqual(saved["intake_source"], "rules")
        self.assertEqual([step["source"] for step in saved["trace"]], ["prefetch", "rules", "rules"])

        self.accept()
        resumed = WaitingWorker(self.db, fail_if_model_restarts, now=lambda: self.at)
        final = resumed.on_delivery("Atlas", "ticket-1", "E17", "A2")
        self.assertEqual(final.decision.action, "confirm_delivery")
        self.assertEqual([revision.number for revision in resumed.history("Atlas", "ticket-1")], [1, 2])

    def test_killed_worker_resumes_at_deadline_before_notification(self):
        from support_investigator.waiting import WaitingWorker

        context = multiprocessing.get_context("spawn")
        # A separate process owns the connection and graph that records the wait.
        parent, child = context.Pipe()
        process = context.Process(target=start_worker_then_wait, args=(self.schema, child))
        process.start()
        child.close()
        try:
            self.assertTrue(parent.poll(15), "Initial worker did not commit the wait")
            self.assertEqual(parent.recv(), "wait")
        finally:
            if process.is_alive():
                process.kill()
            process.join(10)
            parent.close()
            process.close()

        self.accept()
        with connect(self.schema) as db:
            worker = WaitingWorker(db, fail_if_model_restarts, now=lambda: self.at)
            final = worker.on_deadline("Atlas", "ticket-1")
            self.assertEqual(final.decision.action, "confirm_delivery")
            self.assertIn("E17/A2/receipt", final.decision.references)
            self.at = case_time("02:10:02")
            self.assertIsNone(worker.on_delivery("Atlas", "ticket-1", "E17", "A2"))
            self.assertEqual([r.number for r in worker.history("Atlas", "ticket-1")], [1, 2])
            self.assertEqual(final.trigger, "deadline")

    def test_event_and_deadline_workers_commit_a_single_terminal_revision(self):
        from support_investigator.waiting import WaitingWorker

        self.worker.start("Atlas", "ticket-1")
        self.accept()
        barrier = Barrier(2)

        def compete(event):
            with connect(self.schema) as db:
                worker = WaitingWorker(db, fail_if_model_restarts, now=lambda: self.at)
                barrier.wait(timeout=10)
                if event:
                    return worker.on_delivery("Atlas", "ticket-1", "E17", "A2")
                return worker.on_deadline("Atlas", "ticket-1")

        with ThreadPoolExecutor(max_workers=2) as pool:
            completed = list(pool.map(compete, [True, False]))
        self.assertEqual(sum(result is not None for result in completed), 1)
        self.assertEqual([r.decision.action for r in self.worker.history("Atlas", "ticket-1")],
                         ["wait", "confirm_delivery"])

    def test_event_first_and_duplicate_delivery(self):
        self.worker.start("Atlas", "ticket-1")
        self.accept("rejected")
        update = self.worker.on_delivery("Atlas", "ticket-1", "E17", "A2")
        self.assertEqual(update.decision.action, "check_access")
        self.assertIn("E17/A2", update.decision.references)
        self.assertIsNone(self.worker.on_deadline("Atlas", "ticket-1"))
        self.assertIsNone(self.worker.on_delivery("Atlas", "ticket-1", "E17", "A2"))

    def test_no_delivery_result_at_deadline_escalates(self):
        self.worker.start("Atlas", "ticket-1")
        self.assertIsNone(self.worker.on_deadline("Atlas", "ticket-1"))
        self.at = case_time("02:10")
        self.assertEqual(self.worker.on_deadline("Atlas", "ticket-1").decision.action, "escalate")

    def test_delivery_committed_during_intake_is_reconciled(self):
        from support_investigator.storage import deliver
        from support_investigator.waiting import WaitingWorker

        def model(ticket, cutoff, evidence, trace, timeout):
            if len(trace) == 2:
                with connect(self.schema) as producer:
                    deliver(producer, "Atlas", "E17", "A2", "success", case_time("02:10"))
                self.at = case_time("02:10")
            return wait_model(ticket, cutoff, evidence, trace, timeout)

        worker = WaitingWorker(self.db, model, now=lambda: self.at)
        update = worker.start("Atlas", "ticket-1")
        self.assertEqual(update.decision.action, "confirm_delivery")
        self.assertEqual([r.number for r in worker.history("Atlas", "ticket-1")], [1, 2])

    def test_rollback_after_graph_resume_leaves_wait_replayable(self):
        self.worker.start("Atlas", "ticket-1")
        self.accept()
        with patch.object(self.worker, "_record", side_effect=RuntimeError("lost worker")):
            with self.assertRaisesRegex(RuntimeError, "lost worker"):
                self.worker.on_deadline("Atlas", "ticket-1")
        self.assertEqual(len(self.worker.history("Atlas", "ticket-1")), 1)
        with connect(self.schema) as db:
            from support_investigator.waiting import WaitingWorker

            worker = WaitingWorker(db, fail_if_model_restarts, now=lambda: self.at)
            result = worker.on_delivery("Atlas", "ticket-1", "E17", "A2")
            self.assertEqual(result.decision.action, "confirm_delivery")

    def test_old_unrelated_and_foreign_notifications_do_not_wake_a_case(self):
        from support_investigator.storage import create_export, deliver

        self.worker.start("Atlas", "ticket-1")
        create_export(self.db, "Other", "E17", "Finance", case_time("02:04"), [["id"]])
        deliver(self.db, "Other", "E17", "A2", "success", case_time("02:05"))
        create_export(self.db, "Atlas", "E99", "Finance", case_time("02:06"), [["id"]])
        deliver(self.db, "Atlas", "E99", "A2", "success", case_time("02:06"))
        self.assertIsNone(self.worker.on_delivery("Atlas", "ticket-1", "E99", "A2"))
        self.assertIsNone(self.worker.on_delivery("Other", "ticket-1", "E17", "A2"))
        self.assertIsNone(self.worker.on_delivery("Atlas", "ticket-1", "E17", "A2"))
        self.assertIsNone(self.worker.on_delivery("Atlas", "ticket-1", "E17", "A1"))
        self.assertEqual(len(self.worker.history("Atlas", "ticket-1")), 1)

    def test_non_waiting_decision_is_final_and_repeated_intake_is_a_noop(self):
        from support_investigator.waiting import WaitingWorker

        decision = '{"action":"escalate","note":"Ask support to investigate.","references":[],"deadline":null}'
        worker = WaitingWorker(self.db, lambda *args: decision, now=lambda: self.at)
        worker.open_case("Atlas", "ticket-1", "Duplicate intake")
        self.assertEqual(worker.start("Atlas", "ticket-1").decision.action, "escalate")
        self.assertIsNone(worker.start("Atlas", "ticket-1"))
        self.assertIsNone(worker.on_deadline("Atlas", "ticket-1"))
        self.assertEqual(len(worker.history("Atlas", "ticket-1")), 1)

    def test_failed_initial_checkpoint_commit_can_be_retried(self):
        with patch.object(self.worker, "_record", side_effect=RuntimeError("lost worker")):
            with self.assertRaisesRegex(RuntimeError, "lost worker"):
                self.worker.start("Atlas", "ticket-1")
        self.assertEqual(self.worker.history("Atlas", "ticket-1"), ())
        self.assertEqual(self.db.execute("SELECT count(*) FROM checkpoints").fetchone()[0], 0)
        self.assertEqual(self.worker.start("Atlas", "ticket-1").decision.action, "wait")
