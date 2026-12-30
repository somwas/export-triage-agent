"""Measure the local delivery-to-private-note path against disposable PostgreSQL."""

import argparse
import json
import os
from collections import defaultdict
from math import ceil
from time import monotonic, sleep
from uuid import uuid4

import httpx
import psycopg

from .agent import ToolCall
from .helpdesk import Dispatcher, Publisher, initialize_helpdesk, persist_ticket
from .retry_case import case_time
from .storage import create_export, deliver, initialize
from .waiting import WaitingWorker, initialize_waiting
from .zendesk import Zendesk


def scripted_wait(ticket, cutoff, evidence, trace, timeout):
    if not trace:
        return ToolCall("find_export_jobs")
    if len(trace) == 1:
        return ToolCall("get_delivery_attempts", "E17")
    return json.dumps({"action": "wait", "note": "Wait until the retry deadline.",
                       "references": ["E17/A1/retry"], "deadline": case_time("02:10").isoformat()})


def unexpected_model(*args):
    raise AssertionError("The known retry should resolve through the hybrid's rules")


def measure(db, ticket, scenario, poll_seconds, *, dispatch_event=None, hybrid=False):
    account = f"Timing-{ticket}"
    create_export(db, account, "E17", "Finance", case_time("02:04"), [["example"], ["1"]])
    deliver(db, account, "E17", "A1", "timeout", case_time("02:05"), retry_at=case_time("02:10"))
    persist_ticket(db, ticket, 712, account, "Our export did not arrive.")
    clock = case_time("02:06")
    worker = WaitingWorker(db, unexpected_model if hybrid else scripted_wait, hybrid=hybrid, now=lambda: clock)
    dispatcher = Dispatcher(worker, poll_delivery=dispatch_event is None)
    dispatcher.tick()
    assert worker.history(account, str(ticket))[-1].decision.action == "wait"
    clock = case_time("02:10")
    notes = []
    times = {}

    def provider(request):
        if request.method == "PUT":
            times["put_started"] = monotonic()
            if scenario == "outage":
                return httpx.Response(503)
            comment = json.loads(request.content)["ticket"]["comment"]
            notes.append({**comment, "id": 41})
            times["accepted"] = monotonic()
            if scenario == "lost_ack":
                raise httpx.ReadTimeout("ack lost", request=request)
            times["ack"] = monotonic()
            return httpx.Response(200)
        if request.url.path.endswith("/comments.json"):
            return httpx.Response(200, json={"comments": notes})
        return httpx.Response(200, json={"ticket": {"organization_id": 712, "updated_at": "version"}})

    adapter = Zendesk("local", "test@example.com", "fixture", transport=httpx.MockTransport(provider))
    try:
        if scenario != "missing":
            deliver(db, account, "E17", "A2", "success", clock)
        start = monotonic()
        sleep(poll_seconds)
        if dispatch_event is not None:
            dispatch_event(db, worker, times)
        elif scenario in {"deadline", "missing"}:
            worker.on_deadline(account, str(ticket))
        else:
            dispatcher.tick()
        times["decision_committed"] = monotonic()
        sleep(poll_seconds)
        publisher = Publisher(db, adapter, now=lambda: clock)
        publisher.tick()
        if scenario in {"lost_ack", "outage"}:
            publisher.tick()
            times["reconciliation_checked"] = monotonic()
        status = db.execute("SELECT status FROM helpdesk_publications WHERE account=%s", (account,)).fetchone()[0]
        history = worker.history(account, str(ticket))
        action = history[-1].decision.action
        assert action == ("escalate" if scenario == "missing" else "confirm_delivery"), action
        assert status == ("reconcile" if scenario == "outage" else "published"), status
        assert len(notes) == (0 if scenario == "outage" else 1)
        assert all(note["public"] is False for note in notes)
        assert len(history) == 2
        return {"scenario": scenario, "status": status, "action": action, "notes": len(notes),
                "revisions": len(history),
                "elapsed_ms": {stage: round((t - start) * 1000, 2) for stage, t in times.items()}}
    finally:
        adapter.close()


def summarize(samples):
    latencies = defaultdict(list)
    status = defaultdict(int)
    for sample in samples:
        status[sample["scenario"] + "/" + sample["status"]] += 1
        ack = sample["elapsed_ms"].get("ack")
        if ack is not None:
            latencies[sample["scenario"]].append(ack)

    def percentile(values, q):
        return sorted(values)[ceil(len(values) * q) - 1]

    return {"ack_latency_ms": {
        scenario: {"n": len(values), "p50": percentile(values, .5), "p95": percentile(values, .95)}
        for scenario, values in latencies.items()
    }, "status_counts": dict(status)}



def measure_kafka(db, topic, bootstrap, samples, poll_seconds, *, hybrid=False):
    from .kafka import consume_one, create_topic, make_consumer, make_producer, relay_one

    create_topic(bootstrap, topic)
    producer = make_producer(bootstrap)
    consumer = make_consumer(bootstrap, topic, topic)

    def dispatch_event(db, worker, times):
        if not relay_one(db, producer, topic):
            raise RuntimeError("Expected an unpublished terminal delivery")
        times["relay_committed"] = monotonic()
        deadline = monotonic() + 15
        while monotonic() < deadline:
            if consume_one(consumer, worker, timeout=0.5):
                return
        raise TimeoutError("Kafka did not deliver the terminal event")

    try:
        return [measure(db, n, "kafka", poll_seconds, dispatch_event=dispatch_event, hybrid=hybrid)
                for n in range(1, samples + 1)]
    finally:
        consumer.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--poll-seconds", type=float, default=0.05)
    parser.add_argument("--kafka", action="store_true", help="Sample the real Kafka delivery path")
    parser.add_argument("--hybrid", action="store_true", help="Use rules-first intake for the known retry")
    args = parser.parse_args()
    bootstrap = os.getenv("TRIAGE_TEST_KAFKA")
    if args.kafka and not bootstrap:
        parser.error("Set TRIAGE_TEST_KAFKA to a disposable broker")
    if args.samples < 1 or args.poll_seconds < 0:
        parser.error("samples must be positive and poll delay must be nonnegative")
    schema = "timing_" + uuid4().hex
    with psycopg.connect(os.environ["TRIAGE_TEST_DSN"], autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {schema}")
        try:
            db.execute(f"SET search_path TO {schema}")
            initialize(db)
            initialize_waiting(db)
            initialize_helpdesk(db)
            if args.kafka:
                samples = measure_kafka(db, schema, bootstrap, args.samples, args.poll_seconds, hybrid=args.hybrid)
                environment = "local PostgreSQL and Kafka, simulated Zendesk"
            else:
                scenarios = ("event", "deadline") * args.samples + ("missing", "lost_ack", "outage")
                samples = [measure(db, n, scenario, args.poll_seconds, hybrid=args.hybrid)
                           for n, scenario in enumerate(scenarios, start=1)]
                environment = "local PostgreSQL and simulated Zendesk"
            intake = "hybrid rules, zero model calls" if args.hybrid else "scripted model"
            print(json.dumps({"environment": f"{environment}, {intake}",
                              "poll_seconds_per_stage": args.poll_seconds,
                              **summarize(samples), "samples": samples}, indent=2))
        finally:
            db.execute(f"DROP SCHEMA {schema} CASCADE")


if __name__ == "__main__":
    main()
