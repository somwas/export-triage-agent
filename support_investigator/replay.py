from dataclasses import dataclass
from datetime import datetime
from typing import Literal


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
    label: str | None = None


@dataclass(frozen=True)
class GenerationFailure(Job):
    """A job that recorded a terminal generation failure."""


@dataclass(frozen=True)
class DeliveryFact(Record):
    job: str


@dataclass(frozen=True)
class DeliveryIssue(DeliveryFact):
    category: Literal["access_denied", "destination_mismatch"]


@dataclass(frozen=True)
class Retry(DeliveryFact):
    due: datetime


@dataclass(frozen=True)
class RetryDisposition(DeliveryFact):
    retry: str
    status: Literal["canceled", "superseded"]

    def __post_init__(self):
        if self.status not in {"canceled", "superseded"}:
            raise ValueError("Invalid retry disposition")


def access_block(evidence: tuple[Record, ...], job: str, since: datetime, cutoff: datetime) -> DeliveryIssue | None:
    return max((r for r in evidence if isinstance(r, DeliveryIssue) and r.job == job
                and r.category == "access_denied" and since <= r.visible_at <= cutoff),
               key=lambda r: (r.visible_at, r.reference), default=None)


def active_retry(evidence: tuple[Record, ...], job: str, cutoff: datetime) -> Retry | None:
    facts = [r for r in evidence if isinstance(r, DeliveryFact) and r.job == job and r.visible_at <= cutoff]
    retry = max((r for r in facts if isinstance(r, Retry)),
                key=lambda r: (r.visible_at, r.reference), default=None)
    if retry is None or retry.due <= cutoff:
        return None
    facts = [r for r in facts if r.account == retry.account]
    if any(isinstance(r, Receipt) for r in facts):
        return None
    if any(isinstance(r, RetryDisposition) and r.retry == retry.reference
           and r.visible_at >= retry.visible_at for r in facts):
        return None
    if access_block(tuple(facts), job, retry.visible_at, cutoff):
        return None
    return retry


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
