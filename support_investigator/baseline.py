"""Replay a casebook ticket and produce a deterministic support recommendation."""

import argparse
from dataclasses import dataclass
from datetime import datetime

from .replay import DeliveryFact, EmptyJobSearch, Job, Receipt, Record, Retry, ScheduleChange
from .cases import SCENARIOS
from .evidence import FixtureTools, materialize
from .retry_case import case_time


@dataclass(frozen=True)
class Decision:
    action: str
    note: str
    references: tuple[str, ...]
    deadline: datetime | None = None


def decide(evidence: tuple[Record, ...], cutoff: datetime) -> Decision:
    """Evaluate one account's time-filtered evidence without access to case labels."""
    jobs = [record for record in evidence if isinstance(record, Job)]
    if len(jobs) > 1:
        choices = ", ".join(f"{job.destination} ({job.reference})" for job in jobs)
        return Decision("clarify", f"Ask which export was expected: {choices}.",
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
    facts = [r for r in evidence if isinstance(r, DeliveryFact) and r.job == job.reference]
    receipt = next((r for r in facts if isinstance(r, Receipt)), None)
    if receipt:
        return Decision("confirm_delivery", f"Ask {job.destination} to check the destination. "
                        f"{receipt.observation}.", (job.reference, receipt.reference))

    references = (job.reference, *(fact.reference for fact in facts))
    retry = max((r for r in facts if isinstance(r, Retry)), key=lambda r: r.visible_at, default=None)
    if retry and cutoff < retry.due:
        return Decision("wait", f"Wait for the pending retry until {retry.due:%H:%M UTC}.",
                        references, retry.due)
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
