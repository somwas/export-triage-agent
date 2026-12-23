"""Case D02. Replay each source independently at the same UTC decision time."""

from datetime import datetime

from .replay import DeliveryFact, Job, Receipt, Record, Retry, snapshot


def case_time(clock_time: str) -> datetime:
    return datetime.fromisoformat(f"2025-05-12T{clock_time}+00:00")


ATTEMPTS = (
    Job("E17", "Atlas", case_time("02:04"), "Finance export generated", "Finance"),
    DeliveryFact("A1", "Atlas", case_time("02:05"), "Delivery timed out", "E17"),
    Retry("A2", "Atlas", case_time("02:05"), "Retry due at 02:10 UTC", "E17", case_time("02:10")),
)
RECEIPT = Receipt("R8", "Atlas", case_time("02:09:58"), "Finance destination accepted E17", "E17")
EVENT = Record("V8", "Atlas", case_time("02:10:02"), "Worker received delivery event for E17/A2/R8")


def replay(clock_time: str, *, missing_outcome: bool = False):
    cutoff = case_time(clock_time)
    evidence = ATTEMPTS if missing_outcome else (*ATTEMPTS, RECEIPT)
    events = () if missing_outcome else (EVENT,)
    return snapshot(evidence, "Atlas", cutoff), snapshot(events, "Atlas", cutoff)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--missing-outcome", action="store_true")
    args = parser.parse_args()
    for clock_time in ("02:06", "02:09:58", "02:10", "02:10:02"):
        evidence, events = replay(clock_time, missing_outcome=args.missing_outcome)
        print(clock_time, "UTC | evidence:", ", ".join(r.reference for r in evidence),
              "| worker events:", ", ".join(r.reference for r in events) or "none")
