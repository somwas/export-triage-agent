"""Resume a PostgreSQL-backed LangGraph investigation on delivery or deadline."""

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import TypedDict
from uuid import uuid4

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg.types.json import Jsonb

from .agent import investigate
from .baseline import Decision
from .replay import Retry, access_block
from .storage import DatabaseTools
from .telemetry import record, span, trace_headers


def initialize_waiting(db):
    """Install checkpoint migrations and case tables on an autocommit connection."""
    PostgresSaver(db).setup()
    db.execute("""
        CREATE TABLE IF NOT EXISTS investigation_cases (
            account text, case_id text, thread_id uuid NOT NULL UNIQUE, ticket text NOT NULL,
            status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'waiting', 'final')),
            revision integer NOT NULL DEFAULT 0, wait_job text, wait_until timestamptz,
            PRIMARY KEY (account, case_id),
            CHECK ((status = 'waiting') = (wait_job IS NOT NULL AND wait_until IS NOT NULL))
        );
        CREATE TABLE IF NOT EXISTS investigation_revisions (
            account text, case_id text, revision integer, trigger_id text NOT NULL,
            decided_at timestamptz NOT NULL, decision jsonb NOT NULL,
            PRIMARY KEY (account, case_id, revision),
            UNIQUE (account, case_id, trigger_id),
            FOREIGN KEY (account, case_id) REFERENCES investigation_cases
        );
        ALTER TABLE investigation_revisions ADD COLUMN IF NOT EXISTS trace_context jsonb NOT NULL DEFAULT '{}'
    """)


@dataclass(frozen=True)
class Revision:
    number: int
    trigger: str
    decided_at: datetime
    decision: Decision


class WaitTarget(TypedDict):
    job: str
    since: str
    until: str


class CaseState(TypedDict, total=False):
    wait: WaitTarget | None
    decision: dict
    trace: list[dict]
    intake_source: str


def decision_payload(decision):
    return {**asdict(decision), "references": list(decision.references),
            "deadline": decision.deadline.isoformat() if decision.deadline else None}


def read_revision(row):
    number, trigger, decided_at, payload = row
    deadline = datetime.fromisoformat(payload["deadline"]) if payload["deadline"] else None
    return Revision(number, trigger, decided_at,
                    Decision(payload["action"], payload["note"], tuple(payload["references"]), deadline))


class WaitingWorker:
    """Use one autocommit PostgreSQL connection per worker."""

    def __init__(self, db, model, *, prefetch_jobs=False, hybrid=False, rules_only=False,
                 now=lambda: datetime.now(timezone.utc)):
        if not db.autocommit:
            raise ValueError("WaitingWorker requires an autocommit connection")
        self.db = db
        self.model = model
        self.prefetch_jobs = prefetch_jobs
        self.hybrid = hybrid
        self.rules_only = rules_only
        self.now = now
        graph = StateGraph(CaseState)
        graph.add_node("await_delivery", self._await_delivery)
        graph.add_conditional_edges(START, lambda state: "await_delivery" if state["wait"] else END,
                                    ["await_delivery", END])
        graph.add_edge("await_delivery", END)
        self.graph = graph.compile(checkpointer=PostgresSaver(db))

    def open_case(self, account, case_id, ticket):
        self.db.execute("""
            INSERT INTO investigation_cases(account, case_id, thread_id, ticket)
            VALUES (%s,%s,%s,%s) ON CONFLICT (account, case_id) DO NOTHING
        """, (account, case_id, uuid4(), ticket))

    def history(self, account, case_id):
        rows = self.db.execute("""
            SELECT revision, trigger_id, decided_at, decision FROM investigation_revisions
            WHERE account=%s AND case_id=%s ORDER BY revision
        """, (account, case_id))
        return tuple(read_revision(row) for row in rows)

    def _locked_case(self, account, case_id):
        return self.db.execute("""
            SELECT thread_id, ticket, status, revision, wait_job, wait_until
            FROM investigation_cases WHERE account=%s AND case_id=%s FOR UPDATE
        """, (account, case_id)).fetchone()

    def start(self, account, case_id):
        with span("investigation.start"), self.db.transaction():
            case = self._locked_case(account, case_id)
            if not case or case[2] != "queued":
                return None
            thread, ticket, _, previous, _, _ = case
            number = previous + 1
            trigger = "intake" if not previous else f"clarification:{number}"
            record("worker_claim", account=account, case=case_id, trigger=trigger)
            config = {"configurable": {"thread_id": str(thread)}}
            cutoff = self.now()
            draft = self._draft(account, ticket, cutoff)
            state = self.graph.invoke(draft, config, durability="sync")
            wait = state["wait"]
            initial = self._record(account, case_id, number, trigger, cutoff, state["decision"], wait)
            if wait:
                at = self.now()
                if self._terminal_attempt(account, wait, at):
                    return self._resume(account, case_id, config, number + 1, "reconcile", at)
                if at >= datetime.fromisoformat(wait["until"]):
                    return self._resume(account, case_id, config, number + 1, "deadline", at)
            return initial

    def on_deadline(self, account, case_id):
        return self._wake(account, case_id)

    def on_delivery(self, account, case_id, job, attempt):
        return self._wake(account, case_id, delivery=(job, attempt))

    def _wake(self, account, case_id, *, delivery=None):
        # The row lock serializes callbacks. The checkpoint writes and application
        # revision share this transaction so a failed commit can be retried.
        trigger_type = "delivery" if delivery is not None else "deadline"
        with span("investigation.resume", attributes={"triage.trigger": trigger_type}), self.db.transaction():
            case = self._locked_case(account, case_id)
            if not case or case[2] != "waiting":
                return None
            thread, _, _, revision, job, until = case
            at = self.now()
            config = {"configurable": {"thread_id": str(thread)}}
            if delivery is None:
                if at < until:
                    return None
                trigger = "deadline"
            else:
                if delivery[0] != job:
                    return None
                wait = self.graph.get_state(config).values["wait"]
                if not self._terminal_attempt(account, wait, at, attempt=delivery[1]):
                    return None
                trigger = "delivery:" + json.dumps(delivery, separators=(",", ":"))
            record("worker_claim", account=account, case=case_id, trigger=trigger, wait_until=until)
            return self._resume(account, case_id, config, revision + 1, trigger, at)

    def _resume(self, account, case_id, config, number, trigger, at):
        wait = self.graph.get_state(config).values["wait"]
        outcome = self._read_outcome(account, wait, at)
        state = self.graph.invoke(Command(resume=outcome), config, durability="sync")
        return self._record(account, case_id, number, trigger, at, state["decision"], None)

    def _record(self, account, case_id, number, trigger, at, payload, wait):
        row = self.db.execute("""
            INSERT INTO investigation_revisions(account, case_id, revision, trigger_id, decided_at,
                                                decision, trace_context)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING revision, trigger_id, decided_at, decision
        """, (account, case_id, number, trigger, at, Jsonb(payload), Jsonb(trace_headers()))).fetchone()
        self.db.execute("""
            UPDATE investigation_cases SET status=%s, revision=%s, wait_job=%s, wait_until=%s
            WHERE account=%s AND case_id=%s
        """, ("waiting" if wait else "final", number, wait["job"] if wait else None,
              datetime.fromisoformat(wait["until"]) if wait else None, account, case_id))
        record("decision_written", account=account, case=case_id, revision=number, trigger=trigger,
               action=payload["action"], deadline=payload["deadline"])
        return read_revision(row)

    def _draft(self, account, ticket, cutoff):
        run = investigate(ticket, DatabaseTools(self.db, account, cutoff), self.model,
                          prefetch_jobs=self.prefetch_jobs, hybrid=self.hybrid, rules_only=self.rules_only)
        decision = run.decision
        wait = None
        if decision.action == "wait":
            candidates = [r for r in run.evidence if isinstance(r, Retry)
                          and r.reference in decision.references and r.due == decision.deadline]
            if len({r.job for r in candidates}) == 1:
                retry = max(candidates, key=lambda r: r.visible_at)
                wait = {"job": retry.job, "since": retry.visible_at.isoformat(), "until": retry.due.isoformat()}
            else:
                decision = Decision("escalate", "Ask support to identify which export is waiting for retry.",
                                    decision.references)
        return {"decision": decision_payload(decision), "wait": wait, "intake_source": run.decision_source,
                "trace": [asdict(step) for step in run.trace]}

    def _read_outcome(self, account, wait, at):
        # Read before running the checkpointed graph. Its background writes
        # then have exclusive use of this connection until invoke returns.
        job = wait["job"]
        # The producer locks this row before updating attempts, receipts and the outbox.
        # Keep those reads consistent if a delivery commits as the deadline fires.
        self.db.execute("SELECT job FROM exports WHERE account=%s AND job=%s FOR SHARE", (account, job))
        tools = DatabaseTools(self.db, account, at)
        receipts = tools.get_delivery_receipt(job)
        if receipts:
            return {"status": "delivered", "observation": receipts[0].observation,
                    "references": [receipts[0].reference]}

        attempts = tools.get_delivery_attempts(job)
        block = access_block(attempts, job, datetime.fromisoformat(wait["since"]), at)
        if block:
            return {"status": "rejected", "references": [block.reference]}
        terminal = self._terminal_attempt(account, wait, at)
        if terminal and terminal[1] == "rejected":
            ref = f"{job}/{terminal[0]}"
            if any(attempt.reference == ref for attempt in attempts):
                return {"status": "rejected", "references": [ref]}
        return {"status": "unknown", "references": [job, *(r.reference for r in attempts)]}

    @staticmethod
    def _await_delivery(state):
        outcome = interrupt(state["wait"])
        if outcome["status"] == "delivered":
            action = "confirm_delivery"
            note = f'{outcome["observation"]}. Ask support to verify the destination.'
        elif outcome["status"] == "rejected":
            action = "check_access"
            note = "The destination rejected delivery. Ask support to check access."
        else:
            action = "escalate"
            note = "Delivery is still unverified. Ask support to investigate the retry."
        decision = Decision(action, note, tuple(outcome["references"]))
        return {"decision": decision_payload(decision), "wait": None}

    def _terminal_attempt(self, account, wait, at, *, attempt=None):
        query = """
            SELECT attempt, outcome FROM terminal_delivery_events WHERE account=%s AND job=%s
            AND occurred_at >= %s AND occurred_at <= %s
        """
        params = [account, wait["job"], datetime.fromisoformat(wait["since"]), at]
        if attempt is not None:
            query += " AND attempt=%s"
            params.append(attempt)
        return self.db.execute(query + " ORDER BY occurred_at DESC, attempt DESC LIMIT 1", params).fetchone()
