"""Persist helpdesk intake, dispatch investigations and publish revisioned private notes."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .zendesk import AmbiguousWrite, HelpdeskError


def initialize_helpdesk(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS helpdesk_tickets (
            ticket_id bigint PRIMARY KEY, organization_id bigint NOT NULL, account text NOT NULL,
            case_id text NOT NULL, UNIQUE (account, case_id),
            FOREIGN KEY (account, case_id) REFERENCES investigation_cases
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


class Dispatcher:
    def __init__(self, worker):
        self.worker = worker

    def tick(self):
        at = self.worker.now()
        db = self.worker.db
        # The decision-time cutoff doubles as a lower bound for outbox events.
        # Intake reconciles any terminal outcome available before it records a wait.
        ready = db.execute("""
            SELECT c.account, c.case_id, c.wait_job, event.attempt, c.wait_until <= %s
            FROM investigation_cases c
            JOIN helpdesk_tickets t USING (account, case_id)
            LEFT JOIN investigation_revisions r USING (account, case_id, revision)
            LEFT JOIN LATERAL (
                SELECT attempt FROM terminal_delivery_events
                WHERE account=c.account AND job=c.wait_job AND occurred_at BETWEEN r.decided_at AND %s
                ORDER BY occurred_at DESC, attempt DESC LIMIT 1
            ) event ON TRUE
            WHERE c.status='waiting' AND (c.wait_until <= %s OR event.attempt IS NOT NULL)
            ORDER BY c.wait_until, c.account, c.case_id LIMIT 20
        """, (at, at, at)).fetchall()
        for account, case, job, attempt, due in ready:
            if attempt and self.worker.on_delivery(account, case, job, attempt):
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
                SELECT c.account, c.case_id, c.revision, t.ticket_id, t.organization_id, r.decision
                FROM investigation_cases c
                JOIN helpdesk_tickets t USING (account, case_id)
                JOIN investigation_revisions r USING (account, case_id, revision)
                LEFT JOIN helpdesk_publications p USING (account, case_id, revision)
                WHERE p.marker IS NULL AND (c.wait_until IS NULL OR c.wait_until > %s)
                ORDER BY r.decided_at, c.account, c.case_id LIMIT 1 FOR UPDATE OF c SKIP LOCKED
            """, (self.now(),)).fetchone()
            if row is None:
                return
            account, case, revision, ticket, organization, decision = row
            # Commit the intent before contacting Zendesk. A process killed after
            # this point can reconcile this marker, but cannot send it a second time.
            marker = self.db.execute("""
                INSERT INTO helpdesk_publications VALUES (%s,%s,%s,%s,'sending',%s,NULL,NULL)
                ON CONFLICT (account, case_id, revision) DO NOTHING RETURNING marker
            """, (account, case, revision, uuid4(), self.now() + timedelta(seconds=30))).fetchone()
        if marker:
            self._send(account, case, revision, ticket, organization, decision, marker[0])

    def _update(self, marker, status, *, note_id=None, issue=None, delay=0):
        self.db.execute("""
            UPDATE helpdesk_publications SET status=%s, note_id=%s, issue=%s, next_check_at=%s
            WHERE marker=%s
        """, (status, note_id, issue, self.now() + timedelta(seconds=delay), marker))

    def _send(self, account, case, revision, ticket, organization, decision, marker):
        with self.db.transaction():
            latest, deadline, job = self.db.execute("""
                SELECT revision,wait_until,wait_job FROM investigation_cases
                WHERE account=%s AND case_id=%s FOR UPDATE
            """, (account, case)).fetchone()
            status = self.db.execute("""
                SELECT status FROM helpdesk_publications WHERE marker=%s FOR UPDATE
            """, (marker,)).fetchone()[0]
            if status != "sending":
                return
            at = self.now()
            if latest != revision or (deadline is not None and deadline <= at):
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
            try:
                note_id = self.provider.post_private(ticket, organization, "\n\n".join(lines))
            except AmbiguousWrite as exc:
                self._update(marker, "reconcile", issue=str(exc))
            except HelpdeskError as exc:
                self._update(marker, "blocked", issue=str(exc))
            else:
                self._update(marker, "published", note_id=note_id)

    def _reconcile(self):
        with self.db.transaction():
            row = self.db.execute("""
                SELECT p.marker, t.ticket_id, t.organization_id FROM helpdesk_publications p
                JOIN helpdesk_tickets t USING (account, case_id)
                WHERE p.status IN ('sending','reconcile') AND p.next_check_at <= %s
                ORDER BY p.next_check_at, p.marker LIMIT 1 FOR UPDATE OF p SKIP LOCKED
            """, (self.now(),)).fetchone()
            if row is None:
                return
            marker, ticket, organization = row
            try:
                note = self.provider.find_private(ticket, organization, f"[export-triage:{marker}]")
            except HelpdeskError as exc:
                self._update(marker, "reconcile", issue=str(exc), delay=60)
                return
            if note is None:
                self._update(marker, "reconcile", issue="Acceptance unverified; review ticket", delay=60)
            else:
                self._update(marker, "published", note_id=note)
