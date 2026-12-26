"""Synthetic operational evidence used by both baselines."""

from datetime import timedelta

from .replay import DeliveryFact, EmptyJobSearch, Job, JobIndex, Receipt, Schedule, ScheduleChange
from .retry_case import ATTEMPTS, RECEIPT, case_time


RETRY_CONTEXT = (
    Schedule("S17", "Atlas", case_time("00:00"), "Finance schedule unchanged at 02:00 UTC"),
    JobIndex("JQ2", "Atlas", case_time("02:06"), "Overnight search returned E17"),
)

SCENARIOS = {
    "schedule": (
        ScheduleChange("S14", "Atlas", case_time("18:00") - timedelta(days=1),
                       "Nightly schedule moved from 02:00 to 03:00 UTC", case_time("03:00")),
        EmptyJobSearch("JQ1", "Atlas", case_time("02:06"), "No overnight jobs through 02:06 UTC"),
    ),
    "retry": (*RETRY_CONTEXT, *ATTEMPTS, RECEIPT),
    "missing": (*RETRY_CONTEXT, *ATTEMPTS),
    "ambiguous": (
        Schedule("S31", "Atlas", case_time("00:00"), "Finance export scheduled for 02:01 UTC"),
        Schedule("S32", "Atlas", case_time("00:00"), "Operations export scheduled for 02:03 UTC"),
        JobIndex("JQ3", "Atlas", case_time("02:06"), "Overnight search returned E31 and E32"),
        DeliveryFact("A31", "Atlas", case_time("02:06"), "Finance delivery pending", "E31"),
        DeliveryFact("A32", "Atlas", case_time("02:06"), "Operations delivery pending", "E32"),
        Job("E31", "Atlas", case_time("02:01"), "Export generated", "Finance"),
        Job("E32", "Atlas", case_time("02:03"), "Export generated", "Operations"),
    ),
    "early_event": (
        *ATTEMPTS,
        Receipt("R5", "Atlas", case_time("02:08"), "Finance accepted E17", "E17"),
    ),
    "access": (
        ATTEMPTS[0],
        DeliveryFact("A6", "Atlas", case_time("02:05"), "Destination rejected write access", "E17"),
    ),
    "delivered": (
        ATTEMPTS[0],
        Receipt("R7", "Atlas", case_time("02:05"), "Finance accepted E17", "E17"),
    ),
    "stale": (
        EmptyJobSearch("JQ8", "Atlas", case_time("01:30"), "Index covers jobs only through 01:30"),
    ),
    "expired": (
        ATTEMPTS[0],
        DeliveryFact("H9", "Atlas", case_time("02:05"), "Attempt history unavailable after retention expiry", "E17"),
    ),
    "destination": (
        Schedule("C10", "Atlas", case_time("01:30"), "Effective destination changed from Finance to Archive"),
        Job("E10", "Atlas", case_time("02:03"), "Export generated", "Archive"),
        DeliveryFact("A10", "Atlas", case_time("02:04"), "Attempt targeted Archive", "E10"),
    ),
    "generation": (
        Job("E11", "Atlas", case_time("02:03"), "Generation failed before any delivery attempt", "Finance"),
    ),
    "tenant": (
        *ATTEMPTS,
        Receipt("R99", "Other", case_time("02:05"), "Destination accepted the other account's job", "E17"),
    ),
}
