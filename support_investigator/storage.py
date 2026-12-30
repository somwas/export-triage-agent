"""Controlled CSV export producer and point-in-time evidence tools on PostgreSQL."""

import csv
import io
from dataclasses import asdict
from datetime import datetime

from psycopg.types.json import Jsonb

from .evidence import EvidenceTools
from .telemetry import span, trace_headers
from .replay import (DeliveryFact, DeliveryIssue, EmptyJobSearch, GenerationFailure, Job, JobIndex,
                     Receipt, Retry, RetryDisposition, Schedule, ScheduleChange)

KINDS = {cls.__name__: cls for cls in (Job, JobIndex, GenerationFailure, EmptyJobSearch, Schedule, ScheduleChange,
                                      DeliveryFact, DeliveryIssue, Retry, RetryDisposition, Receipt)}


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS evidence (
            account text, reference text, kind text NOT NULL, visible_at timestamptz NOT NULL,
            job text, payload jsonb NOT NULL, PRIMARY KEY(account, reference));
        CREATE INDEX IF NOT EXISTS evidence_scope ON evidence(account, kind, job, visible_at);
        CREATE TABLE IF NOT EXISTS exports (
            account text, job text, destination text NOT NULL, content text NOT NULL,
            PRIMARY KEY(account, job));
        CREATE TABLE IF NOT EXISTS accepted_exports (
            account text, job text, attempt text, content text NOT NULL,
            PRIMARY KEY(account, job, attempt), FOREIGN KEY(account,job) REFERENCES exports);
        CREATE TABLE IF NOT EXISTS outbox (
            account text, job text, attempt text, outcome text NOT NULL,
            occurred_at timestamptz NOT NULL, retry_at timestamptz,
            PRIMARY KEY(account, job, attempt), FOREIGN KEY(account,job) REFERENCES exports);
        ALTER TABLE outbox ADD COLUMN IF NOT EXISTS kafka_published_at timestamptz;
        ALTER TABLE outbox ADD COLUMN IF NOT EXISTS trace_context jsonb NOT NULL DEFAULT '{}';
        CREATE INDEX IF NOT EXISTS outbox_unpublished ON outbox(occurred_at)
            WHERE kafka_published_at IS NULL AND
            (outcome IN ('success', 'rejected') OR (outcome='timeout' AND retry_at IS NULL));
        CREATE OR REPLACE VIEW terminal_delivery_events AS
            SELECT account,job,attempt,outcome,occurred_at FROM outbox
            WHERE outcome IN ('success', 'rejected') OR (outcome='timeout' AND retry_at IS NULL)
    """)


def insert_record(db, record):
    payload = {key: value.isoformat() if isinstance(value, datetime) else value
               for key, value in asdict(record).items()}
    db.execute("INSERT INTO evidence VALUES (%s,%s,%s,%s,%s,%s)",
               (record.account, record.reference, type(record).__name__, record.visible_at,
                getattr(record, "job", None), Jsonb(payload)))


class DatabaseTools(EvidenceTools):
    def __init__(self, db, account, cutoff):
        super().__init__(account, cutoff)
        self.db = db

    def _read(self, kinds, *, job=None, start=None):
        query = "SELECT kind,payload FROM evidence WHERE account=%s AND visible_at<=%s AND kind=ANY(%s)"
        params = [self.account, self.cutoff, [kind.__name__ for kind in kinds]]
        if job is not None:
            query += " AND job=%s"
            params.append(job)
        if start is not None:
            query += " AND visible_at>=%s"
            params.append(start)
        rows = []
        for kind, payload in self.db.execute(query + " ORDER BY visible_at DESC, reference DESC", params):
            for field in ("visible_at", "due", "next_run"):
                if field in payload:
                    payload[field] = datetime.fromisoformat(payload[field])
            rows.append(KINDS[kind](**payload))
        return tuple(rows)


def create_export(db, account, job, destination, at, rows, *, label=None):
    buffer = io.StringIO(newline="")
    csv.writer(buffer).writerows(rows)
    with db.transaction():
        db.execute("INSERT INTO exports VALUES (%s,%s,%s,%s)", (account, job, destination, buffer.getvalue()))
        insert_record(db, Job(job, account, at, "Export generated", destination, label))


def deliver(db, account, job, attempt, outcome, at, *, retry_at=None):
    """Apply one controlled destination response. Replaying an identical attempt is idempotent."""
    if outcome not in {"success", "timeout", "rejected"}:
        raise ValueError("Unknown delivery outcome")
    if retry_at is not None and (outcome != "timeout" or retry_at <= at):
        raise ValueError("Only a timeout can schedule a future retry")
    with span("export.commit_delivery", attributes={"triage.outcome": outcome}), db.transaction():
        row = db.execute("SELECT destination,content FROM exports WHERE account=%s AND job=%s FOR UPDATE",
                         (account, job)).fetchone()
        if row is None:
            raise ValueError("Unknown export")
        previous = db.execute("SELECT outcome,occurred_at,retry_at FROM outbox "
                              "WHERE account=%s AND job=%s AND attempt=%s", (account, job, attempt)).fetchone()
        if previous:
            if previous != (outcome, at, retry_at):
                raise ValueError("Conflicting replay of committed attempt")
            return
        last = db.execute("SELECT outcome,retry_at FROM outbox WHERE account=%s AND job=%s "
                          "ORDER BY occurred_at DESC,attempt DESC LIMIT 1", (account, job)).fetchone()
        if last and (last[0] != "timeout" or last[1] is None or at < last[1]):
            raise ValueError("No retry is due")
        destination, content = row
        ref = f"{job}/{attempt}"
        descriptions = {"success": "Destination accepted delivery", "timeout": "Delivery timed out",
                        "rejected": "Destination rejected write access"}
        if outcome == "rejected":
            insert_record(db, DeliveryIssue(ref, account, at, descriptions[outcome], job, "access_denied"))
        else:
            insert_record(db, DeliveryFact(ref, account, at, descriptions[outcome], job))
        if outcome == "success":
            db.execute("INSERT INTO accepted_exports VALUES (%s,%s,%s,%s)", (account, job, attempt, content))
            insert_record(db, Receipt(ref + "/receipt", account, at, f"{destination} accepted {job}", job))
        if retry_at:
            insert_record(db, Retry(ref + "/retry", account, at, f"Retry due at {retry_at.isoformat()}", job, retry_at))
        db.execute("""
            INSERT INTO outbox(account, job, attempt, outcome, occurred_at, retry_at, trace_context)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
        """, (account, job, attempt, outcome, at, retry_at, Jsonb(trace_headers())))
