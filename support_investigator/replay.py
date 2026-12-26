from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Record:
    reference: str
    account: str
    visible_at: datetime
    observation: str


def snapshot(records: tuple[Record, ...], account: str, as_of: datetime) -> tuple[Record, ...]:
    """Return the operational evidence visible to this account at the replay cutoff."""
    return tuple(
        record for record in records
        if record.account == account and record.visible_at <= as_of
    )


@dataclass(frozen=True)
class Job(Record):
    destination: str


@dataclass(frozen=True)
class DeliveryFact(Record):
    job: str


@dataclass(frozen=True)
class Retry(DeliveryFact):
    due: datetime


@dataclass(frozen=True)
class Receipt(DeliveryFact):
    pass


@dataclass(frozen=True)
class ScheduleChange(Record):
    next_run: datetime


@dataclass(frozen=True)
class EmptyJobSearch(Record):
    """Authoritative empty result, current through visible_at."""


@dataclass(frozen=True)
class Schedule(Record):
    """A time-stamped operational configuration."""


@dataclass(frozen=True)
class JobIndex(Record):
    """A recorded job-index read."""
