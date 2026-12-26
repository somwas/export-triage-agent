"""Run a controlled CSV delivery against a local PostgreSQL destination."""

import argparse
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg

from .baseline import decide
from .evidence import materialize
from .storage import DatabaseTools, create_export, deliver, initialize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outcome", choices=("success", "rejected", "timeout", "delayed-retry"))
    args = parser.parse_args()
    dsn = os.environ.get("TRIAGE_TEST_DSN")
    if not dsn:
        parser.exit(2, "Set TRIAGE_TEST_DSN to the local demo database.\n")
    account = "demo-" + uuid4().hex
    start = datetime.now(timezone.utc).replace(hour=2, minute=5, second=0, microsecond=0)
    due = start + timedelta(minutes=5)
    with psycopg.connect(dsn, autocommit=True) as db:
        initialize(db)
        create_export(db, account, "E17", "Finance", start, [["invoice", "total"], ["001", "25"]])
        if args.outcome in ("timeout", "delayed-retry"):
            deliver(db, account, "E17", "A1", "timeout", start, retry_at=due)
        else:
            deliver(db, account, "E17", "A1", args.outcome, start)
        if args.outcome == "delayed-retry":
            deliver(db, account, "E17", "A2", "success", due)
        for cutoff in (start, due):
            records = materialize(DatabaseTools(db, account, cutoff))
            decision = decide(records, cutoff)
            print(cutoff.isoformat(), decision.action, decision.note, decision.references)
        events = db.execute("SELECT job,attempt,outcome FROM outbox WHERE account=%s ORDER BY occurred_at",
                            (account,)).fetchall()
        print("Committed events:", events)


if __name__ == "__main__":
    main()
