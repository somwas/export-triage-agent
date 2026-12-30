"""Replay a casebook ticket and produce a deterministic support recommendation."""

import argparse
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from .replay import (DeliveryFact, DeliveryIssue, EmptyJobSearch, GenerationFailure, Job, Receipt, Record,
                     RetryDisposition, ScheduleChange, active_retry)
from .cases import SCENARIOS
from .evidence import FixtureTools, materialize
from .retry_case import case_time


@dataclass(frozen=True)
class Decision:
    action: str
    note: str
    references: tuple[str, ...]
    deadline: datetime | None = None


def identify_job(ticket: str, jobs: list[Job]) -> Job | None:
    """Match whole catalog labels or IDs. Conflicting matches need clarification."""
    text = " ".join(ticket.casefold().split())
    named = [job for job in jobs if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
                                      for raw in (job.reference, job.label)
                                      if raw and (name := " ".join(raw.casefold().split())))]
    return named[0] if len(named) == 1 else None


def clarification_choices(jobs: list[Job]) -> str:
    names = [job.label or job.destination for job in jobs]
    occurrences = Counter(name.casefold() for name in names)
    return ", ".join(
        f"{name} ({job.reference})" if occurrences[name.casefold()] == 1
        else f"{name}, {job.destination}, indexed at {job.visible_at:%H:%M UTC} ({job.reference})"
        for name, job in zip(names, jobs)
    )


def decide(evidence: tuple[Record, ...], cutoff: datetime, *, ticket: str = "") -> Decision:
    """Evaluate one account's time-filtered evidence without access to case labels."""
    jobs = [record for record in evidence if isinstance(record, Job)]
    if len(jobs) > 1 and (named := identify_job(ticket, jobs)):
        jobs = [named]
    if len(jobs) > 1:
        return Decision("clarify", f"Ask which export was expected: {clarification_choices(jobs)}.",
                        tuple(job.reference for job in jobs))
    if not jobs:
        search = next((r for r in evidence if isinstance(r, EmptyJobSearch)), None)
        change = next((r for r in evidence if isinstance(r, ScheduleChange)), None)
        if search and change and search.visible_at == cutoff < change.next_run:
            return Decision("confirm_schedule", f"{change.observation}. Confirm the intended time.",
                            (search.reference, change.reference))
        if search:
            return Decision("refresh", f"Job search coverage ends at {search.visible_at:%H:%M UTC}. "
                            "Refresh the index before diagnosing delivery.", (search.reference,))
        return Decision("refresh", "Refresh the overnight job search before diagnosing delivery.", ())

    job = jobs[0]
    if isinstance(job, GenerationFailure):
        return Decision("inspect_generation", f"Ask support to investigate generation for job {job.reference}.",
                        (job.reference,))
    facts = [r for r in evidence if isinstance(r, DeliveryFact) and r.job == job.reference]
    receipt = next((r for r in facts if isinstance(r, Receipt)), None)
    if receipt:
        return Decision("confirm_delivery", f"Ask {job.destination} to check the destination. "
                        f"{receipt.observation.rstrip('. ')}.", (job.reference, receipt.reference))

    references = (job.reference, *(fact.reference for fact in facts))
    retry = active_retry(evidence, job.reference, cutoff)
    if retry:
        return Decision("wait", f"Wait for the pending retry until {retry.due:%H:%M UTC}.",
                        references, retry.due)
    issue = max((r for r in facts if isinstance(r, DeliveryIssue)), key=lambda r: r.visible_at, default=None)
    if issue and issue.category == "access_denied":
        return Decision("check_access", "Ask support to check the destination's access settings.", references)
    if issue and issue.category == "destination_mismatch":
        return Decision("verify_destination", "Ask support to verify the intended destination.", references)
    if any(isinstance(fact, RetryDisposition) for fact in facts):
        return Decision("escalate", "Ask support to verify the next attempt after the retry state changed.",
                        references)
    return Decision("escalate", "Hand off the unverified delivery for investigation.", references)


def fixed_bundle(scenario: str, clock_time: str) -> tuple[tuple[Record, ...], datetime]:
    cutoff = case_time(clock_time)
    return materialize(FixtureTools(SCENARIOS[scenario], "Atlas", cutoff)), cutoff


def investigate(scenario: str, clock_time: str) -> Decision:
    return decide(*fixed_bundle(scenario, clock_time))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("--at", default="02:06", help="UTC replay time (HH:MM or HH:MM:SS)")
    args = parser.parse_args()
    decision = investigate(args.scenario, args.at)
    print(f"{decision.action}: {decision.note}")
    print("Evidence:", ", ".join(decision.references) or "none")
