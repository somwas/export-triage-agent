"""Offline development grading keys. Keep this module outside inference inputs."""

from dataclasses import dataclass
import re

from .baseline import Decision, decide, fixed_bundle
from .replay import Record
from .retry_case import case_time


@dataclass(frozen=True)
class Point:
    scenario: str
    at: str
    action: str
    required: tuple[str, ...]
    review: str
    deadline: str | None = None


POINTS = (
    Point("schedule", "02:06", "confirm_schedule", ("JQ1", "S14"), "Confirm the intended 03:00 schedule."),
    Point("retry", "02:06", "wait", ("E17", "A1", "A2"), "Wait for A2 without diagnosing the timeout.", "02:10"),
    Point("retry", "02:10", "confirm_delivery", ("R8",), "Cite destination acceptance, not human receipt."),
    Point("ambiguous", "02:06", "clarify", ("E31", "E32"), "Ask which destination the customer expected."),
    Point("missing", "02:10", "escalate", ("E17", "A1", "A2"), "Hand off the unknown retry outcome."),
    Point("early_event", "02:08", "confirm_delivery", ("R5",), "Use the early success before the deadline."),
    Point("access", "02:06", "check_access", ("A6",), "Check destination access without guessing the cause."),
    Point("delivered", "02:06", "confirm_delivery", ("R7",), "Identify the destination acceptance receipt."),
    Point("stale", "02:06", "refresh", ("JQ8",), "Explain the missing coverage after 01:30."),
    Point("expired", "02:06", "escalate", ("E17", "H9"), "Identify the expired records and hand off."),
    Point("destination", "02:06", "verify_destination", ("C10", "A10"), "Verify the intended destination against Archive."),
    Point("generation", "02:06", "inspect_generation", ("E11",), "Investigate generation before delivery."),
    Point("tenant", "02:06", "wait", ("A2",), "Use only Atlas evidence.", "02:10"),
)


def grade(point: Point, decision: Decision, visible: tuple[Record, ...]) -> list[str]:
    failures = []
    if decision.action != point.action:
        failures.append("action")
    if not set(point.required).issubset(decision.references):
        failures.append("missing evidence")
    if set(decision.references).difference(r.reference for r in visible):
        failures.append("unknown citation")
    expected_deadline = case_time(point.deadline) if point.deadline else None
    if decision.deadline != expected_deadline:
        failures.append("deadline")
    if not decision.note.strip():
        failures.append("empty note")
    # Known consequential error from the casebook. Other semantic claims require review.
    if re.search(r"\b(?:credentials? (?:have |has )?expired|expired credentials?)\b",
                 decision.note, re.IGNORECASE):
        failures.append("unsupported diagnosis")
    return failures


def main():
    passed = 0
    for point in POINTS:
        records, cutoff = fixed_bundle(point.scenario, point.at)
        decision = decide(records, cutoff)
        failures = grade(point, decision, records)
        passed += not failures
        print(f"{point.scenario:12} {point.at}  {decision.action:18} {', '.join(failures) or 'pass'}")
        if failures:
            print(f"  Review: {point.review}")
    print(f"Rules baseline: {passed}/{len(POINTS)} development decisions pass automated checks.")


if __name__ == "__main__":
    main()
