"""Relay committed terminal delivery events and resume cases from Kafka."""

import json
from dataclasses import asdict, dataclass

from confluent_kafka import Consumer, KafkaError, KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic
from opentelemetry.trace import SpanKind

from .telemetry import record, span, trace_headers


@dataclass(frozen=True)
class DeliveryEvent:
    account: str
    job: str
    attempt: str

    def encode(self):
        return json.dumps({"version": 1, **asdict(self)}).encode()

    def key(self):
        return json.dumps([self.account, self.job], separators=(",", ":")).encode()

    @classmethod
    def decode(cls, value):
        event = json.loads(value)
        if (not isinstance(event, dict) or set(event) != {"version", "account", "job", "attempt"}
                or type(event["version"]) is not int or event["version"] != 1
                or not all(isinstance(event[key], str) and event[key] for key in ("account", "job", "attempt"))):
            raise ValueError("Invalid delivery event")
        return cls(event["account"], event["job"], event["attempt"])


def create_topic(bootstrap, topic):
    admin = AdminClient({"bootstrap.servers": bootstrap})
    try:
        admin.create_topics([NewTopic(topic, num_partitions=3, replication_factor=1)],
                            operation_timeout=10, request_timeout=15)[topic].result()
    except KafkaException as error:
        if error.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
            raise


def make_producer(bootstrap):
    return Producer({"bootstrap.servers": bootstrap, "enable.idempotence": True, "message.timeout.ms": 5000})


def make_consumer(bootstrap, group, topic):
    consumer = Consumer({
        "bootstrap.servers": bootstrap, "group.id": group, "auto.offset.reset": "earliest",
        "enable.auto.commit": False, "enable.auto.offset.store": False,
    })
    consumer.subscribe([topic])
    return consumer


def relay_one(db, producer, topic):
    """Mark one outbox row only after the broker acknowledges the event."""
    with db.transaction():
        row = db.execute("""
            SELECT o.account, o.job, o.attempt, o.trace_context
            FROM outbox o JOIN terminal_delivery_events e USING (account, job, attempt)
            WHERE o.kafka_published_at IS NULL AND o.occurred_at <= now()
            ORDER BY o.occurred_at, o.account, o.job, o.attempt
            LIMIT 1 FOR UPDATE OF o SKIP LOCKED
        """).fetchone()
        if row is None:
            return False

        event = DeliveryEvent(*row[:3])
        delivery_errors = []
        with span("kafka.publish", kind=SpanKind.PRODUCER, headers=row[3],
                  attributes={"messaging.system": "kafka", "messaging.destination.name": topic}):
            producer.produce(topic, key=event.key(), value=event.encode(),
                             headers=list(trace_headers().items()),
                             on_delivery=lambda error, message: delivery_errors.append(error))
            if producer.flush(6) or not delivery_errors:
                raise TimeoutError("Kafka publication was not acknowledged")
            if delivery_errors[0] is not None:
                raise KafkaException(delivery_errors[0])
            db.execute("""
                UPDATE outbox SET kafka_published_at=clock_timestamp()
                WHERE account=%s AND job=%s AND attempt=%s
            """, (event.account, event.job, event.attempt))
    return True


def read_trace_headers(headers):
    result = {}
    for key, value in headers or ():
        if key in {"traceparent", "tracestate"} and isinstance(value, bytes):
            try:
                result[key] = value.decode("ascii")
            except UnicodeDecodeError:
                continue
    return result


def consume_one(consumer, worker, *, timeout=1):
    """Commit an offset after every matching case has been processed."""
    message = consumer.poll(timeout)
    if message is None:
        return False
    if message.error():
        raise KafkaException(message.error())
    with span("kafka.consume", kind=SpanKind.CONSUMER, headers=read_trace_headers(message.headers()),
              attributes={"messaging.system": "kafka", "messaging.destination.name": message.topic()}):
        try:
            event = DeliveryEvent.decode(message.value())
        except (TypeError, ValueError):
            record("kafka_event_rejected", partition=message.partition(), offset=message.offset())
        else:
            # Include queued cases to synchronize with an intake transaction
            # which may be about to checkpoint a wait for this job.
            cases = worker.db.execute("""
                SELECT c.case_id FROM investigation_cases c
                JOIN helpdesk_tickets t USING (account, case_id)
                WHERE c.account=%s AND (c.status='queued' OR (c.status='waiting' AND c.wait_job=%s))
                ORDER BY c.case_id
            """, (event.account, event.job)).fetchall()
            for case, in cases:
                worker.on_delivery(event.account, case, event.job, event.attempt)
        for offset in consumer.commit(message=message, asynchronous=False):
            if offset.error is not None:
                raise KafkaException(offset.error)
    return True
