"""Persist helpdesk intake, dispatch investigations and publish revisioned private notes."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .replay import active_retry
from .storage import DatabaseTools
from .zendesk import AmbiguousWrite, HelpdeskError
from .telemetry import record, span


def initialize_helpdesk(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS helpdesk_tickets (
            ticket_id bigint PRIMARY KEY, organization_id bigint NOT NULL, account text NOT NULL,
            case_id text NOT NULL, UNIQUE (account, case_id),
            FOREIGN KEY (account, case_id) REFERENCES investigation_cases
        );
        CREATE TABLE IF NOT EXISTS helpdesk_clarifications (
            ticket_id bigint REFERENCES helpdesk_tickets, comment_id bigint,
            PRIMARY KEY (ticket_id, comment_id)
        );
        CREATE TABLE IF NOT EXISTS helpdesk_publications (
            account text, case_id text, revision integer, marker uuid NOT NULL UNIQUE,
            status text NOT NULL CHECK (status IN ('sending','published','reconcile','blocked','superseded')),
            next_check_at timestamptz NOT NULL, note_id bigint, issue text,
            PRIMARY KEY (account, case_id, revision),
            FOREIGN KEY (account, case_id, revision)
                REFERENCES investigation_revisions(account, case_id, revision)
        )
    """)


def persist_ticket(db, ticket, organization, account, description):
    case_id = str(ticket)
    with db.transaction():
        db.execute("""
            INSERT INTO investigation_cases(account, case_id, thread_id, ticket)
            VALUES (%s,%s,%s,%s) ON CONFLICT (account, case_id) DO NOTHING
        """, (account, case_id, uuid4(), description))
        link = db.execute("""
            INSERT INTO helpdesk_tickets(ticket_id, organization_id, account, case_id)
            VALUES (%s,%s,%s,%s) ON CONFLICT (ticket_id) DO NOTHING
            RETURNING ticket_id
        """, (ticket, organization, account, case_id)).fetchone()
        if link is None and db.execute("""
            SELECT organization_id, account FROM helpdesk_tickets WHERE ticket_id=%s
        """, (ticket,)).fetchone() != (organization, account):
            raise ValueError("Ticket is linked to another organization")


def persist_clarification(db, ticket, organization, account, comment, detail):
    with db.transaction():
        row = db.execute("""
            SELECT c.case_id, r.decision->>'action', c.status
            FROM helpdesk_tickets t JOIN investigation_cases c USING (account, case_id)
            JOIN investigation_revisions r USING (account, case_id, revision)
            WHERE t.ticket_id=%s AND t.organization_id=%s AND c.account=%s FOR UPDATE OF c
        """, (ticket, organization, account)).fetchone()
        if row is None or row[1:] != ("clarify", "final"):
            return
        saved = db.execute("""
            INSERT INTO helpdesk_clarifications VALUES (%s,%s)
            ON CONFLICT DO NOTHING RETURNING comment_id
        """, (ticket, comment)).fetchone()
        if saved:
            db.execute("""
                UPDATE investigation_cases SET status='queued', thread_id=%s, ticket=right(ticket || %s, 8000)
                WHERE account=%s AND case_id=%s
            """, (uuid4(), "\nSupport-confirmed clarification: " + detail, account, row[0]))


class Dispatcher:
    def __init__(self, worker, *, poll_delivery=True):
        self.worker = worker
        self.poll_delivery = poll_delivery

    def tick(self):
        at = self.worker.now()
        db = self.worker.db
        # The decision-time cutoff doubles as a lower bound for outbox events.
        # Intake reconciles any terminal outcome available before it records a wait.
        ready = db.execute("""
            SELECT c.account, c.case_id, c.wait_job, event.attempt, c.wait_until <= %s, event.occurred_at
            FROM investigation_cases c
            JOIN helpdesk_tickets t USING (account, case_id)
            LEFT JOIN investigation_revisions r USING (account, case_id, revision)
            LEFT JOIN LATERAL (
                SELECT attempt, occurred_at FROM terminal_delivery_events
                WHERE %s AND account=c.account AND job=c.wait_job AND occurred_at BETWEEN r.decided_at AND %s
                ORDER BY occurred_at DESC, attempt DESC LIMIT 1
            ) event ON TRUE
            WHERE c.status='waiting' AND (c.wait_until <= %s OR event.attempt IS NOT NULL)
            ORDER BY c.wait_until, c.account, c.case_id LIMIT 20
        """, (at, self.poll_delivery, at, at)).fetchall()
        for account, case, job, attempt, due, occurred in ready:
            if attempt:
                record("delivery_observed", account=account, case=case, attempt=attempt, occurred_at=occurred)
                if self.worker.on_delivery(account, case, job, attempt):
                    continue
            if due:
                self.worker.on_deadline(account, case)

        queued = db.execute("""
            SELECT account, case_id FROM investigation_cases
            JOIN helpdesk_tickets USING (account, case_id)
            WHERE status='queued' ORDER BY account, case_id LIMIT 1
        """).fetchone()
        if queued:
            self.worker.start(*queued)


class Publisher:
    def __init__(self, db, provider, *, now=lambda: datetime.now(timezone.utc)):
        if not db.autocommit:
            raise ValueError("Publisher requires an autocommit connection")
        self.db = db
        self.provider = provider
        self.now = now

    def tick(self):
        self._reconcile()
        with self.db.transaction():
            row = self.db.execute("""
                SELECT c.account, c.case_id, c.revision, t.ticket_id, t.organization_id, r.decision, r.trace_context
                FROM investigation_cases c
                JOIN helpdesk_tickets t USING (account, case_id)
                JOIN investigation_revisions r USING (account, case_id, revision)
                LEFT JOIN helpdesk_publications p USING (account, case_id, revision)
                WHERE p.marker IS NULL AND c.status <> 'queued' AND (c.wait_until IS NULL OR c.wait_until > %s)
                ORDER BY r.decided_at, c.account, c.case_id LIMIT 1 FOR UPDATE OF c SKIP LOCKED
            """, (self.now(),)).fetchone()
            if row is None:
                return
            account, case, revision, ticket, organization, decision, headers = row
            # Commit the intent before contacting Zendesk. A process killed after
            # this point can reconcile this marker, but cannot send it a second time.
            marker = self.db.execute("""
                INSERT INTO helpdesk_publications VALUES (%s,%s,%s,%s,'sending',%s,NULL,NULL)
                ON CONFLICT (account, case_id, revision) DO NOTHING RETURNING marker
            """, (account, case, revision, uuid4(), self.now() + timedelta(seconds=30))).fetchone()
        if marker:
            with span("helpdesk.publish_note", headers=headers) as publication:
                self._send(account, case, revision, ticket, organization, decision, marker[0])
                status, = self.db.execute("SELECT status FROM helpdesk_publications WHERE marker=%s",
                                          (marker[0],)).fetchone()
                publication.set_attribute("triage.publication.status", status)

    def _update(self, marker, status, *, note_id=None, issue=None, delay=0):
        self.db.execute("""
            UPDATE helpdesk_publications SET status=%s, note_id=%s, issue=%s, next_check_at=%s
            WHERE marker=%s
        """, (status, note_id, issue, self.now() + timedelta(seconds=delay), marker))

    def _send(self, account, case, revision, ticket, organization, decision, marker):
        with self.db.transaction():
            latest, deadline, job, case_status = self.db.execute("""
                SELECT revision,wait_until,wait_job,status FROM investigation_cases
                WHERE account=%s AND case_id=%s FOR UPDATE
            """, (account, case)).fetchone()
            status = self.db.execute("""
                SELECT status FROM helpdesk_publications WHERE marker=%s FOR UPDATE
            """, (marker,)).fetchone()[0]
            if status != "sending":
                return
            at = self.now()
            if latest != revision or case_status == "queued" or (deadline is not None and deadline <= at):
                self._update(marker, "superseded")
                return
            if job:
                attempts = DatabaseTools(self.db, account, at).get_delivery_attempts(job)
                current = active_retry(attempts, job, at)
                if not current or current.due != deadline or current.reference not in decision["references"]:
                    self._update(marker, "superseded")
                    return
            outcome_available = job and self.db.execute("""
                SELECT 1 FROM terminal_delivery_events
                WHERE account=%s AND job=%s AND occurred_at BETWEEN (
                    SELECT decided_at FROM investigation_revisions WHERE account=%s AND case_id=%s AND revision=%s
                ) AND %s LIMIT 1
            """, (account, job, account, case, revision, at)).fetchone()
            if outcome_available:
                self._update(marker, "superseded")
                return
            references = ", ".join(decision["references"]) or "None available"
            lines = [f"Export triage recommendation · revision {revision}", decision["note"],
                     f"Evidence: {references}"]
            if deadline:
                lines.append(f"Valid until {deadline.isoformat()}")
            lines.append(f"[export-triage:{marker}]")
            record("publication_started", account=account, case=case, revision=revision)
            try:
                note_id = self.provider.post_private(ticket, organization, "\n\n".join(lines))
            except AmbiguousWrite as exc:
                self._update(marker, "reconcile", issue=str(exc))
            except HelpdeskError as exc:
                self._update(marker, "blocked", issue=str(exc))
            else:
                self._update(marker, "published", note_id=note_id)
                record("publication_acknowledged", account=account, case=case, revision=revision)

    def _reconcile(self):
        with self.db.transaction():
            row = self.db.execute("""
                SELECT p.marker, t.ticket_id, t.organization_id, r.trace_context FROM helpdesk_publications p
                JOIN investigation_revisions r USING (account, case_id, revision)
                JOIN helpdesk_tickets t USING (account, case_id)
                WHERE p.status IN ('sending','reconcile') AND p.next_check_at <= %s
                ORDER BY p.next_check_at, p.marker LIMIT 1 FOR UPDATE OF p SKIP LOCKED
            """, (self.now(),)).fetchone()
            if row is None:
                return
            marker, ticket, organization, headers = row
            try:
                with span("helpdesk.reconcile_note", headers=headers) as reconciliation:
                    note = self.provider.find_private(ticket, organization, f"[export-triage:{marker}]")
                    reconciliation.set_attribute("triage.publication.found", note is not None)
            except HelpdeskError as exc:
                self._update(marker, "reconcile", issue=str(exc), delay=60)
                return
            if note is None:
                self._update(marker, "reconcile", issue="Acceptance unverified; review ticket", delay=60)
            else:
                self._update(marker, "published", note_id=note)
                record("publication_reconciled", ticket=ticket)
