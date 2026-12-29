"""Account-bound evidence reads shared by fixture replays and the PostgreSQL service."""

from datetime import datetime
from .replay import (DeliveryFact, DeliveryIssue, EmptyJobSearch, GenerationFailure, Job, JobIndex, Receipt, Record,
                     Retry, RetryDisposition, Schedule, ScheduleChange, snapshot)


class EvidenceTools:
    def __init__(self, account, cutoff):
        self.account = account
        self.cutoff = cutoff

    def _read(self, kinds, *, job=None, start=None):
        raise NotImplementedError

    def find_export_jobs(self):
        start = self.cutoff.replace(hour=0, minute=0, second=0, microsecond=0)
        rows = self._read((Job, GenerationFailure, JobIndex, EmptyJobSearch), start=start)
        if rows:
            return rows
        ref = f"jobs/{self.account}/{start.isoformat()}/{self.cutoff.isoformat()}"
        return (EmptyJobSearch(ref, self.account, self.cutoff, f"No jobs in {start} through {self.cutoff}"),)

    def get_schedule_history(self):
        return self._read((ScheduleChange, Schedule))

    def get_delivery_attempts(self, job):
        return self._read((Retry, RetryDisposition, DeliveryIssue, DeliveryFact), job=job)

    def get_delivery_receipt(self, job):
        return self._read((Receipt,), job=job)


class FixtureTools(EvidenceTools):
    def __init__(self, records: tuple[Record, ...], account: str, cutoff: datetime):
        super().__init__(account, cutoff)
        self.records = snapshot(records, account, cutoff)

    def _read(self, kinds, *, job=None, start=None):
        rows = (r for r in self.records if type(r) in kinds
                and (job is None or r.job == job)
                and (start is None or r.visible_at >= start))
        return tuple(sorted(rows, key=lambda r: (r.visible_at, r.reference), reverse=True))


def materialize(tools):
    """One job index, latest schedule per reference and evidence for the two newest jobs."""
    index = tools.find_export_jobs()
    records = [*index, *tools.get_schedule_history()]
    jobs = [record.reference for record in index if isinstance(record, Job)]
    for job in jobs[:2]:
        records.extend(tools.get_delivery_attempts(job))
        records.extend(tools.get_delivery_receipt(job)[:1])
    return tuple(records)
