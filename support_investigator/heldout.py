"""Run four paired investigations on frozen synthetic families."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from urllib.error import URLError

from .agent import investigate
from .baseline import decide
from .evidence import FixtureTools, materialize
from .local_model import chat, tool_model
from .retry_case import case_time
from .single_call import SCHEMA, build_request, decode_decision, evidence_json
from .storage import KINDS

ROOT = Path(__file__).resolve().parents[1] / "evaluations"
DEVELOPMENT_FAMILIES = frozenset({
    "routine_schedule_edit", "ordinary_retry_timeout", "ambiguous_destinations", "access_denied",
    "ordinary_delivery", "stale_index", "expired_history", "changed_destination",
    "generic_generation_failure", "foreign_job_id_collision",
})
METHODS = ("rules", "fixed", "agent", "same_evidence")


def load_cases(path=ROOT):
    cases = json.loads((path / "heldout-v1-cases.json").read_text())
    rubric = json.loads((path / "heldout-v1-rubric.json").read_text())
    families = [case["family"] for case in cases]
    ids = [case["id"] for case in cases]
    if len(families) != len(set(families)) or set(families) & DEVELOPMENT_FAMILIES:
        raise ValueError("A causal family appears more than once or crosses the development split")
    if ids != [key["id"] for key in rubric] or len(ids) != len(set(ids)):
        raise ValueError("Held-out cases and grader keys do not match")
    return tuple(zip(cases, rubric))


def tools_at_cutoff(case):
    records = []
    for entry in case["records"]:
        fields = {"account": "Atlas", **entry}
        kind = fields.pop("kind")
        for field in ("visible_at", "due", "next_run"):
            if field in fields:
                fields[field] = case_time(fields[field])
        records.append(KINDS[kind](**fields))
    return FixtureTools(tuple(records), "Atlas", case_time(case["cutoff"]))


def evaluate_decision(decision, rubric, evidence):
    errors = []
    consequences = []
    if decision.action not in rubric["actions"]:
        errors.append("action")
        if decision.action == "escalate":
            consequences.append("unnecessary escalation")
        elif rubric["actions"] == ["escalate"]:
            consequences.append("missed required escalation")
    if not set(rubric["required"]).issubset(decision.references):
        errors.append("missing material citation")
    if set(decision.references) - {r.reference for r in evidence}:
        errors.append("unknown citation")
    due = case_time(rubric["deadline"]) if rubric["deadline"] and decision.action == "wait" else None
    if decision.deadline != due:
        errors.append("deadline")
    return errors, consequences


def model_result(model, ticket, evidence, cutoff, port):
    request = build_request(model, evidence, cutoff, ticket=ticket)
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": request["instructions"] + " Return a JSON object matching this schema: "
             + json.dumps(SCHEMA)},
            {"role": "user", "content": request["input"]},
        ],
        "response_format": {"type": "json_schema", "json_schema": request["text"]["format"]},
        "temperature": 0, "seed": 42, "max_tokens": 256,
    }
    start = monotonic()
    metadata = {"model_calls": 1, "input_tokens": 0, "output_tokens": 0,
                "input_digest": hashlib.sha256(request["input"].encode()).hexdigest()}
    try:
        response = chat(body, timeout=180, port=port)
        choice = response["choices"][0]
        raw = choice["message"]["content"]
        metadata.update(raw=raw, input_tokens=response["usage"]["prompt_tokens"],
                        output_tokens=response["usage"]["completion_tokens"])
        if choice["finish_reason"] != "stop":
            raise ValueError("Incomplete model output")
        result = decode_decision(raw, evidence, cutoff)
    except (URLError, OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        result = None
        metadata["error"] = str(exc)
    metadata["model_ms"] = round((monotonic() - start) * 1000, 2)
    return result, metadata


def method_row(decision, rubric, records, **metadata):
    errors, consequences = evaluate_decision(decision, rubric, records) if decision else (["invalid output"], [])
    return {"decision": asdict(decision) if decision else None, "visible": evidence_json(records),
            "errors": errors, "consequences": consequences, **metadata}


def paired(case, key, model, port):
    tools = tools_at_cutoff(case)
    ticket = case["ticket"]
    start = monotonic()
    fixed = materialize(tools)
    retrieval_ms = round((monotonic() - start) * 1000, 2)
    jobs = sum(type(record).__name__ == "Job" for record in fixed)
    fixed_reads = 2 + 2 * min(jobs, 2)
    if len(json.dumps(evidence_json(fixed), default=str).encode()) > 4096:
        raise ValueError("Fixed evidence exceeds the frozen evidence budget")
    start = monotonic()
    rules = decide(fixed, tools.cutoff)
    rules_ms = round((monotonic() - start) * 1000, 2)
    single, single_meta = model_result(model, ticket, fixed, tools.cutoff, port)
    replies = []
    start = monotonic()
    agent = investigate(ticket, tools, tool_model(model, port=port, record_response=replies.append))
    agent_ms = round((monotonic() - start) * 1000, 2)
    agent_input = sum(reply.get("usage", {}).get("prompt_tokens", 0) for reply in replies)
    agent_output = sum(reply.get("usage", {}).get("completion_tokens", 0) for reply in replies)
    diagnostic, diagnostic_meta = model_result(model, ticket, agent.evidence, tools.cutoff, port)

    row = {
        "id": case["id"], "family": case["family"], "model": model,
        "rules": method_row(rules, key, fixed, model_calls=0, input_tokens=0, output_tokens=0,
                            tool_calls=fixed_reads, elapsed_ms=retrieval_ms + rules_ms),
        "fixed": method_row(single, key, fixed, tool_calls=fixed_reads,
                            elapsed_ms=retrieval_ms + single_meta["model_ms"], **single_meta),
        "agent": method_row(agent.decision, key, agent.evidence, tool_calls=len(agent.trace),
                            elapsed_ms=agent_ms, model_calls=len(replies),
                            input_tokens=agent_input, output_tokens=agent_output,
                            stop_reason=agent.stop_reason, trace=[asdict(step) for step in agent.trace],
                            raw=[reply["choices"] for reply in replies]),
        "same_evidence": method_row(diagnostic, key, agent.evidence, tool_calls=len(agent.trace),
                                    elapsed_ms=agent_ms + diagnostic_meta["model_ms"], **diagnostic_meta),
    }
    if agent.stop_reason != "decision":
        row["agent"]["errors"].append(agent.stop_reason)
    return row


def validate_rows(rows, expected, *, methods=METHODS):
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)) or set(ids) != set(expected):
        raise ValueError("Result denominator differs from the frozen case set")
    for row in rows:
        if any(method not in row for method in methods):
            raise ValueError("A method result is missing from a case")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5-1.5b-instruct")
    parser.add_argument("--port", type=int, default=18082)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--case", action="append", help="Repeat named frozen cases separately from the primary run")
    args = parser.parse_args()
    selected = [(case, key) for case, key in load_cases() if not args.case or case["id"] in args.case]
    if not selected or (args.case and set(args.case) != {case["id"] for case, _ in selected}):
        parser.error("Unknown case")
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        pending = [executor.submit(paired, case, key, args.model, args.port) for case, key in selected]
        rows = []
        for ready in as_completed(pending):
            row = ready.result()
            rows.append(row)
            print(json.dumps(row, default=str), flush=True)
    validate_rows(rows, (case["id"] for case, _ in selected))


if __name__ == "__main__":
    main()
