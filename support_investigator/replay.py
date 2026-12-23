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
