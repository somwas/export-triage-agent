import os
import unittest
from time import monotonic
from unittest.mock import Mock, patch
from uuid import uuid4

from support_investigator.retry_case import case_time


@unittest.skipUnless(os.getenv("TRIAGE_TEST_DSN") and os.getenv("TRIAGE_TEST_KAFKA"),
                     "set TRIAGE_TEST_DSN and TRIAGE_TEST_KAFKA for the broker round trip")
class KafkaIntegrationTests(unittest.TestCase):
    def test_broker_replay_keeps_one_revision_and_one_note_in_the_delivery_trace(self):
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

        from support_investigator.helpdesk import Dispatcher, Publisher, initialize_helpdesk, persist_ticket
        from support_investigator.kafka import create_topic, make_consumer, make_producer, relay_one
        from support_investigator.storage import create_export, deliver, initialize
        from support_investigator.waiting import WaitingWorker, initialize_waiting
        from test_waiting import connect, wait_model

        bootstrap = os.environ["TRIAGE_TEST_KAFKA"]
        run_id = uuid4().hex
        topic = f"triage-test-{run_id}"
        create_topic(bootstrap, topic)
        db = connect("kafka_test_" + run_id)
        self.addCleanup(db.close)
        db.execute(f"CREATE SCHEMA kafka_test_{run_id}")
        self.addCleanup(db.execute, f"DROP SCHEMA kafka_test_{run_id} CASCADE")
        initialize(db)
        initialize_waiting(db)
        initialize_helpdesk(db)
        provider = TracerProvider(resource=Resource.create({"service.name": "export-triage-integration"}))
        if endpoint := os.getenv("TRIAGE_TEST_OTLP_TRACES_ENDPOINT"):
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        exporter = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        self.addCleanup(provider.shutdown)
        at = case_time("02:06")
        worker = WaitingWorker(db, wait_model, now=lambda: at)
        producer = make_producer(bootstrap)
        persist_ticket(db, 42, 712, "Atlas", "Private ticket text")
        create_export(db, "Atlas", "E17", "Finance", case_time("02:04"), [["private CSV"]])
        deliver(db, "Atlas", "E17", "A1", "timeout", case_time("02:05"), retry_at=case_time("02:10"))
        dispatcher = Dispatcher(worker, poll_delivery=False)
        dispatcher.tick()
        self.assertEqual(worker.history("Atlas", "42")[-1].decision.action, "wait")
        self.assertFalse(relay_one(db, producer, topic), "Only terminal events should be relayed")

        at = case_time("02:10")
        with patch("support_investigator.telemetry.tracer", provider.get_tracer("kafka-test")):
            deliver(db, "Atlas", "E17", "A2", "success", at)
            with self.assertRaisesRegex(RuntimeError, "relay interrupted"):
                with db.transaction():
                    self.assertTrue(relay_one(db, producer, topic))
                    raise RuntimeError("relay interrupted after broker acknowledgment")
            self.assertIsNone(db.execute("SELECT kafka_published_at FROM outbox WHERE attempt='A2'").fetchone()[0])
            self.assertTrue(relay_one(db, producer, topic))
            self.assertFalse(relay_one(db, producer, topic))

            original_delivery = worker.on_delivery

            def lose_offset(*args):
                original_delivery(*args)
                raise RuntimeError("consumer interrupted before offset commit")

            consumer = make_consumer(bootstrap, run_id, topic)
            try:
                with patch.object(worker, "on_delivery", side_effect=lose_offset):
                    with self.assertRaisesRegex(RuntimeError, "consumer interrupted"):
                        self._consume(consumer, worker)
            finally:
                consumer.close()

            self.assertEqual([r.decision.action for r in worker.history("Atlas", "42")],
                             ["wait", "confirm_delivery"])
            consumer = make_consumer(bootstrap, run_id, topic)
            try:
                self._consume(consumer, worker)
                self._consume(consumer, worker)
            finally:
                consumer.close()
            dispatcher.tick()

            helpdesk = Mock()
            helpdesk.post_private.return_value = 123
            publisher = Publisher(db, helpdesk, now=lambda: at)
            publisher.tick()
            publisher.tick()
            self.assertEqual(helpdesk.post_private.call_count, 1)
            self.assertIn("E17/A2/receipt", helpdesk.post_private.call_args.args[2])
            self.assertEqual(len(worker.history("Atlas", "42")), 2)

        spans = exporter.get_finished_spans()
        publication = next(item for item in spans if item.name == "helpdesk.publish_note")
        names = {item.name for item in spans if item.context.trace_id == publication.context.trace_id}
        self.assertTrue({"export.commit_delivery", "kafka.publish", "kafka.consume",
                         "investigation.resume", "helpdesk.publish_note"}.issubset(names))
        self.assertEqual(publication.attributes["triage.publication.status"], "published")
        self.assertNotIn("Private ticket text", str([item.attributes for item in spans]))

    def _consume(self, consumer, worker):
        from support_investigator.kafka import consume_one

        deadline = monotonic() + 15
        while monotonic() < deadline:
            if consume_one(consumer, worker, timeout=0.5):
                return
        self.fail("Kafka did not deliver the expected event")
