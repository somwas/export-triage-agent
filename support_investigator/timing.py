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


def measure(db, ticket, scenario, poll_seconds):
    account = f"Timing-{ticket}"
    create_export(db, account, "E17", "Finance", case_time("02:04"), [["example"], ["1"]])
    deliver(db, account, "E17", "A1", "timeout", case_time("02:05"), retry_at=case_time("02:10"))
    persist_ticket(db, ticket, 712, account, "Our export did not arrive.")
    clock = case_time("02:06")
    worker = WaitingWorker(db, scripted_wait, now=lambda: clock)
    dispatcher = Dispatcher(worker)
    dispatcher.tick()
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
        if scenario in {"deadline", "missing"}:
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
        action = worker.history(account, str(ticket))[-1].decision.action
        assert action == ("escalate" if scenario == "missing" else "confirm_delivery"), action
        assert status == ("reconcile" if scenario == "outage" else "published"), status
        assert len(notes) == (0 if scenario == "outage" else 1)
        assert all(note["public"] is False for note in notes)
        return {"scenario": scenario, "status": status, "action": action,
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--poll-seconds", type=float, default=0.05)
    args = parser.parse_args()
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
            scenarios = ("event", "deadline") * args.samples + ("missing", "lost_ack", "outage")
            samples = [measure(db, n, scenario, args.poll_seconds)
                       for n, scenario in enumerate(scenarios, start=1)]
            print(json.dumps({"environment": "local PostgreSQL and simulated Zendesk, scripted model",
                              "poll_seconds_per_stage": args.poll_seconds,
                              **summarize(samples), "samples": samples}, indent=2))
        finally:
            db.execute(f"DROP SCHEMA {schema} CASCADE")


if __name__ == "__main__":
    main()
