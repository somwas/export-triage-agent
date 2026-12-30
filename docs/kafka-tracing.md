# Kafka and traceable recovery

PostgreSQL commits each delivery outcome and its outbox row together. A relay publishes terminal outcomes to the Kafka topic `export.delivery.v1`. The message carries the account, job and attempt. Its partition key groups events for the same account and job. The relay marks the outbox row after broker acknowledgment.

The consumer checks the authoritative PostgreSQL records before moving a case forward. It commits its offset after all matching cases have been processed. A crash after the Kafka acknowledgment or before the offset commit can cause a duplicate. Existing case locks and revision checks make the second delivery a no-op. The deadline worker keeps running and can recover from an absent Kafka notification.

```mermaid
flowchart LR
    X[Export delivery] --> O[(PostgreSQL evidence and outbox)]
    O --> R[Outbox relay]
    R --> K[Kafka]
    K --> C[Consumer]
    C --> W[Waiting investigation]
    D[Deadline worker] --> W
    W --> P[(Checkpoint and decision revision)]
    P --> N[Private-note publisher]
```

## Run the Kafka recovery test and inspect its trace

From the repo root, install the helpdesk requirements into the demo virtual environment and start the local services.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements-helpdesk.txt
docker compose --profile streaming --profile tracing up -d --wait
export TRIAGE_TEST_DSN=postgresql://postgres:localdev@127.0.0.1:15432/postgres
export TRIAGE_TEST_KAFKA=127.0.0.1:29092
export TRIAGE_TEST_OTLP_TRACES_ENDPOINT=http://127.0.0.1:4318/v1/traces
.venv/bin/python -m unittest discover -s tests -p test_kafka.py -v
```

The test uses real PostgreSQL and Kafka, scripted intake, and a simulated private-note publisher. It verifies a single final revision and one note after both interruption points. In the Jaeger UI at `http://127.0.0.1:16686`, search for the service `export-triage-integration` and look for `helpdesk.publish_note`. The delivery, relay, consumer, resume and note spans share one trace. W3C trace context is carried in Kafka headers and saved with the revision so the publisher can continue the trace. Span attributes use operational metadata only.

## Run the Kafka-enabled workers

Set these variables in each service shell. The tracing endpoint is optional. Keep the demo Kafka and Jaeger listeners on loopback.

```sh
export TRIAGE_DSN=postgresql://postgres:localdev@127.0.0.1:15432/postgres
export TRIAGE_KAFKA_BOOTSTRAP_SERVERS=127.0.0.1:29092
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
.venv/bin/python -m support_investigator.service init
.venv/bin/python -m support_investigator.service kafka-init
```

Run `service relay`, `service consume` and `service dispatch` in separate shells with the same variables. The dispatcher handles intake and due deadlines when Kafka is configured. With the broker variable unset, it also polls PostgreSQL for delivery outcomes. The Zendesk API and publisher setup is documented separately. If processing fails, restart the consumer with the same group to retry from its last committed offset. [Zendesk setup](zendesk-sandbox.md)

GitHub Actions installs the pinned dependencies and runs the full suite with disposable PostgreSQL and Kafka containers on pull requests and pushes to `main`. The trace assertion runs in memory in CI and needs no Jaeger or Zendesk credentials.

## Local freshness measurement

Run the timing harness with the PostgreSQL and Kafka test variables above:

```sh
.venv/bin/python -m support_investigator.timing --kafka --samples 12 --poll-seconds 1
```

In 12 local Kafka runs, the time from delivery commit to simulated private-note acknowledgment was **2.10 seconds p50** and **2.85 seconds p95**. From the relay's PostgreSQL commit after the broker acknowledgment, it was **1.07 seconds p50** and **1.82 seconds p95**. All 12 runs published one note. The primary timer includes two one-second harness delays for relay and publishing, real Kafka and PostgreSQL work, and a simulated Zendesk response. Intake and the scheduled retry wait occur before the timer starts. These are local samples with scripted model decisions. Live provider latency and performance under load remain unmeasured. [Raw Kafka samples](../evaluations/kafka-timing.json)

The hybrid simulation uses the same command with `--hybrid`. Rules chose the initial retry wait in all 12 runs with zero model calls. Kafka delivery resumed each checkpoint and the Zendesk HTTP adapter sent one private note per case. The two revisions capture the wait and the confirmed delivery. Simulated acknowledgment measured **2.17 seconds p50** and **2.33 seconds p95**. The recovery simulation exercises event delivery, deadline, missing outcome, lost acknowledgment, and outage. A lost acknowledgment reconciles to the existing private note, while an unresolved outage stays in reconciliation. [Hybrid Kafka samples](../evaluations/hybrid-kafka-timing.json) · [Recovery samples](../evaluations/hybrid-recovery-timing.json)
