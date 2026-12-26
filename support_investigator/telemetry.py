"""Structured operational events without ticket text or model output."""

import json
import logging
from datetime import datetime, timezone

logger = logging.getLogger("export_triage")


def record(event, **fields):
    if logger.isEnabledFor(logging.INFO):
        logger.info("%s", json.dumps({"event": event, "at": datetime.now(timezone.utc).isoformat(),
                                    **fields}, default=str))
