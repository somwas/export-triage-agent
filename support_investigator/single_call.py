"""Compare a single OpenAI Responses API call with the offline rules baseline."""

import argparse
import json
import os
from dataclasses import asdict
from datetime import datetime
from urllib.error import URLError
from urllib.request import Request, urlopen

from .baseline import SCENARIOS, Decision, fixed_bundle
from .replay import Record, Retry, active_retry

TICKET = "Last night's scheduled export never arrived."

ACTIONS = ["wait", "clarify", "confirm_schedule", "confirm_delivery", "escalate", "refresh",
           "check_access", "verify_destination", "inspect_generation"]
SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ACTIONS},
        "note": {"type": "string"},
        "references": {"type": "array", "items": {"type": "string"}},
        "deadline": {"type": ["string", "null"]},
    },
    "required": ["action", "note", "references", "deadline"],
    "additionalProperties": False,
}


def evidence_json(records: tuple[Record, ...]) -> list[dict]:
    return [dict(kind=type(record).__name__, **{k: v for k, v in asdict(record).items() if v is not None})
            for record in records]


def build_request(model: str, records: tuple[Record, ...], cutoff: datetime, *, ticket: str = TICKET) -> dict:
    evidence = evidence_json(records)
    return {
        "model": model,
        "store": False,
        "instructions": (
            "Write a private support note with one next action. Use only the supplied evidence. "
            "Cite record references that support your note. Distinguish unknown from failed. "
            "For wait, give the scheduled retry deadline in ISO 8601 with timezone. "
            "For other actions use a null deadline."
        ),
        "input": json.dumps({"ticket": ticket,
                             "as_of": cutoff.isoformat(), "evidence": evidence}, default=str),
        "text": {"format": {"type": "json_schema", "name": "decision", "strict": True, "schema": SCHEMA}},
    }


def decode_response(response: dict, records: tuple[Record, ...], cutoff: datetime) -> Decision:
    parts = [part["text"] for item in response.get("output", []) if item["type"] == "message"
             for part in item["content"] if part["type"] == "output_text"]
    if response.get("status") != "completed" or len(parts) != 1:
        raise ValueError("Model did not return a complete decision")
    return decode_decision(parts[0], records, cutoff)


def decode_decision(text: str, records: tuple[Record, ...], cutoff: datetime, *, verify_retry: bool = True) -> Decision:
    data = json.loads(text)
    if not isinstance(data, dict) or set(data) != set(SCHEMA["required"]):
        raise ValueError("Invalid support decision")
    refs = data["references"]
    if (not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs)
            or not set(refs).issubset(r.reference for r in records)):
        raise ValueError("Unknown evidence citation")
    action = data["action"]
    if action not in ACTIONS or not isinstance(data["note"], str) or not data["note"].strip():
        raise ValueError("Invalid support decision")
    raw_deadline = data["deadline"]
    if raw_deadline is not None and not isinstance(raw_deadline, str):
        raise ValueError("Invalid deadline")
    deadline = datetime.fromisoformat(raw_deadline) if raw_deadline is not None else None
    if action == "wait":
        permitted = {r.due for r in records if isinstance(r, Retry) and r.reference in refs and r.due > cutoff
                     and (not verify_retry or active_retry(records, r.job, cutoff) == r)}
        if deadline not in permitted:
            raise ValueError("Wait requires a cited future retry deadline")
    elif deadline is not None:
        raise ValueError("Unexpected deadline")
    return Decision(action, data["note"], tuple(refs), deadline)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("--at", default="02:06")
    parser.add_argument("--model", required=True)
    parser.add_argument("--show-request", action="store_true", help="Inspect the input offline")
    args = parser.parse_args()
    records, cutoff = fixed_bundle(args.scenario, args.at)
    body = build_request(args.model, records, cutoff)
    if args.show_request:
        print(json.dumps(body, indent=2))
    else:
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            parser.exit(2, "Live evaluation requires OPENAI_API_KEY.\n")
        request = Request("https://api.openai.com/v1/responses", data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        try:
            with urlopen(request, timeout=45) as result:
                response = json.load(result)
            decision = decode_response(response, records, cutoff)
        except (URLError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            parser.exit(1, f"Single-call evaluation failed: {exc}\n")
        print(json.dumps({"decision": asdict(decision), "model": response["model"],
                          "usage": response.get("usage")}, default=str, indent=2))
