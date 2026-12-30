import os
import unittest
from uuid import uuid4

from support_investigator.cases import SCENARIOS
from support_investigator.evidence import FixtureTools, materialize
from support_investigator.retry_case import case_time


class FixtureContract(unittest.TestCase):
    def test_empty_result_has_stable_scoped_reference(self):
        tools = FixtureTools((), "Atlas", case_time("02:06"))
        first = tools.find_export_jobs()
        self.assertEqual(first, tools.find_export_jobs())
        self.assertEqual(first[0].account, "Atlas")
        self.assertNotEqual(first[0].reference, FixtureTools((), "Other", case_time("02:06")).find_export_jobs()[0].reference)


@unittest.skipUnless(os.getenv("TRIAGE_TEST_DSN"), "set TRIAGE_TEST_DSN to a disposable PostgreSQL database")
class DatabaseContract(unittest.TestCase):
    def setUp(self):
        import psycopg
        from support_investigator.storage import initialize
        self.db = psycopg.connect(os.environ["TRIAGE_TEST_DSN"], autocommit=True)
        self.addCleanup(self.db.close)
        self.schema = "test_" + uuid4().hex
        self.db.execute(f"CREATE SCHEMA {self.schema}")
        self.addCleanup(self.db.execute, f"DROP SCHEMA {self.schema} CASCADE")
        self.db.execute(f"SET search_path TO {self.schema}")
        initialize(self.db)

    def test_all_fixtures_match_scoped_database_reads(self):
        from support_investigator.storage import DatabaseTools, insert_record
        for name, rows in SCENARIOS.items():
            for row in rows:
                insert_record(self.db, row)
            for clock in ("02:06", "02:10"):
                with self.subTest(name=name, clock=clock):
                    cutoff = case_time(clock)
                    memory = FixtureTools(rows, "Atlas", cutoff)
                    stored = DatabaseTools(self.db, "Atlas", cutoff)
                    self.assertEqual(materialize(memory), materialize(stored))
                    self.assertEqual(stored.get_delivery_receipt("E17"), memory.get_delivery_receipt("E17"))
            self.db.execute("DELETE FROM evidence")

    def test_rollback_retry_and_scoped_receipt(self):
        from support_investigator.storage import DatabaseTools, create_export, deliver
        start = case_time("02:05")
        create_export(self.db, "Atlas", "E17", "Finance", start, [["id"], ["15"]])
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            with self.db.transaction():
                deliver(self.db, "Atlas", "E17", "A1", "success", start)
                raise RuntimeError("rollback")
        self.assertEqual(self.db.execute("SELECT count(*) FROM outbox").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM accepted_exports").fetchone()[0], 0)
        for _ in range(2):
            deliver(self.db, "Atlas", "E17", "A1", "timeout", start, retry_at=case_time("02:10"))
        with self.assertRaises(ValueError):
            deliver(self.db, "Atlas", "E17", "A2", "success", start)
        deliver(self.db, "Atlas", "E17", "A2", "success", case_time("02:10"))
        tools = DatabaseTools(self.db, "Atlas", case_time("02:10"))
        self.assertEqual(len(tools.get_delivery_receipt("E17")), 1)
        self.assertFalse(DatabaseTools(self.db, "Other", case_time("02:10")).get_delivery_receipt("E17"))
        self.assertEqual(self.db.execute("SELECT attempt FROM outbox ORDER BY attempt").fetchall(), [("A1",), ("A2",)])
        self.assertEqual(self.db.execute("SELECT content FROM accepted_exports").fetchone()[0], "id\r\n15\r\n")
        with self.assertRaises(ValueError):
            deliver(self.db, "Atlas", "E17", "A1", "rejected", start)

    def test_rejection_records_reason_without_accepting_the_export(self):
        from support_investigator.storage import DatabaseTools, create_export, deliver
        start = case_time("02:05")
        create_export(self.db, "Atlas", "E17", "Finance", start, [["id"], ["15"]])
        deliver(self.db, "Atlas", "E17", "A1", "rejected", start)
        tools = DatabaseTools(self.db, "Atlas", start)
        self.assertEqual(tools.get_delivery_attempts("E17")[0].observation,
                         "Destination rejected write access")
        self.assertEqual(tools.get_delivery_receipt("E17"), ())
        self.assertEqual(self.db.execute("SELECT outcome FROM outbox").fetchall(), [("rejected",)])

    def test_catalog_label_round_trips_and_old_job_payload_still_loads(self):
        from support_investigator.storage import DatabaseTools, create_export

        start = case_time("02:03")
        create_export(self.db, "Atlas", "NL", "Archive", start, [["id"]], label="APAC invoice")
        create_export(self.db, "Atlas", "OLD", "Archive", start, [["id"]])
        self.db.execute("UPDATE evidence SET payload=payload - 'label' WHERE reference='OLD'")
        jobs = DatabaseTools(self.db, "Atlas", start).find_export_jobs()
        self.assertEqual({job.reference: job.label for job in jobs}, {"NL": "APAC invoice", "OLD": None})

    def test_rollback_leaves_no_attempt_or_receipt_visible_to_tools(self):
        from support_investigator.storage import DatabaseTools, create_export, deliver
        start = case_time("02:05")
        create_export(self.db, "Atlas", "E", "Finance", start, [["id"]])
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            with self.db.transaction():
                deliver(self.db, "Atlas", "E", "A", "success", start)
                raise RuntimeError("interrupted")
        tools = DatabaseTools(self.db, "Atlas", start)
        self.assertEqual((tools.get_delivery_attempts("E"), tools.get_delivery_receipt("E")), ((), ()))
