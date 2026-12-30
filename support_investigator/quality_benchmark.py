"""Evaluate compact decision proposals and expose the stages behind each result."""

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from time import monotonic
from urllib.error import URLError

from .agent import investigate
from .baseline import decide
from .decision_contract import decode_proposal, parse_proposal
from .evaluation_review import blind_packet, summarize
from .evidence import materialize
from .heldout import DEVELOPMENT_FAMILIES, METHODS, ROOT, load_cases, method_row, tools_at_cutoff, validate_rows
from .local_model import native_tool_call, propose_once, tool_model
from .replay import Job
from .single_call import evidence_json

DEV_CASES = frozenset({"H06", "H19", "H20", "H28"})
V2_DEVELOPMENT_FAMILIES = frozenset({
    "lease_guard_visible_at_cutoff", "multipart_acknowledgment", "handover_access_or_route", "audit_period_reference",
})
MODELS_ERRORS = (URLError, OSError, ValueError, KeyError, TypeError, IndexError)


def development_cases():
    for case, rubric in load_cases():
        if case["id"] not in DEV_CASES:
            continue
        if case["id"] == "H20":
            records = [dict(record, kind="RetryDisposition", retry="P1", status="canceled")
                       if record["reference"] == "A2" else record for record in case["records"]]
            case = dict(case, records=records)
        yield case, rubric
    for case, rubric in fresh_cases():
        if case["family"] in V2_DEVELOPMENT_FAMILIES:
            yield case, rubric


def fresh_cases(path=ROOT):
    """Load the original v2 benchmark, including cases since promoted to development."""
    cases = json.loads((path / "quality-v2-cases.json").read_text())
    rubrics = json.loads((path / "quality-v2-rubric.json").read_text())
    historical = DEVELOPMENT_FAMILIES.union(case["family"] for case, _ in load_cases())
    if historical.intersection(case["family"] for case in cases):
        raise ValueError("Fresh cases overlap the historical families")
    if any(count != 2 for count in Counter(case["family"] for case in cases).values()):
        raise ValueError("A fresh case family must contain both counterfactual variants")
    ids = [case["id"] for case in cases]
    if ids != [rubric["id"] for rubric in rubrics] or len(ids) != len(set(ids)):
        raise ValueError("Fresh cases and rubrics do not match")
    return list(zip(cases, rubrics))


def contract_from_reply(response):
    function = native_tool_call(response)
    if function["name"] != "submit_decision":
        raise ValueError("Expected a decision proposal")
    text = function["arguments"]
    parse_proposal(text)
    return text


def usage(replies):
    return {
        "model_calls": len(replies),
        "input_tokens": sum(r.get("usage", {}).get("prompt_tokens", 0) for r in replies),
        "output_tokens": sum(r.get("usage", {}).get("completion_tokens", 0) for r in replies),
    }


def single(model, ticket, records, cutoff, port):
    decision = None
    replies = []
    contract = False
    raw = None
    error = None
    start = monotonic()
    try:
        response = propose_once(model, ticket, cutoff, records, port=port)
        replies.append(response)
        raw = contract_from_reply(response)
        contract = True
        decision = decode_proposal(raw, records, cutoff)
    except MODELS_ERRORS as exc:
        error = f"{type(exc).__name__}: {exc}"
    return decision, {"contract_pass": contract, "error": error, "raw": raw,
                      "model_ms": round((monotonic() - start) * 1000, 2), **usage(replies)}


def scored(decision, rubric, records, *, contract_pass, **meta):
    row = method_row(decision, rubric, records, **meta)
    row["stages"] = {
        "contract": contract_pass,
        "retrieval": set(rubric["required"]).issubset(r.reference for r in records),
        "decision": not row["errors"] and row.get("stop_reason", "decision") == "decision",
    }
    if row.get("stop_reason", "decision") != "decision":
        row["errors"].append(row["stop_reason"])
    return row


def baseline_results(ticket, tools, rubric, model, port):
    start = monotonic()
    fixed = materialize(tools)
    fixed_reads = 2 + 2 * min(sum(isinstance(r, Job) for r in fixed), 2)
    if len(json.dumps(evidence_json(fixed), default=str).encode()) > 4096:
        raise ValueError("Fixed evidence exceeds the comparison budget")
    gathering_ms = (monotonic() - start) * 1000
    start = monotonic()
    rules = decide(fixed, tools.cutoff, ticket=ticket)
    rules_ms = round(gathering_ms + (monotonic() - start) * 1000, 2)
    fixed_decision, fixed_meta = single(model, ticket, fixed, tools.cutoff, port)
    return {
        "rules": scored(rules, rubric, fixed, contract_pass=True, elapsed_ms=rules_ms,
                        tool_calls=fixed_reads, **usage([])),
        "fixed": scored(fixed_decision, rubric, fixed, tool_calls=fixed_reads,
                        elapsed_ms=round(gathering_ms + fixed_meta["model_ms"], 2), **fixed_meta),
    }


def paired(case, rubric, model, port, *, verify_escalation=False):
    tools = tools_at_cutoff(case)
    ticket = case["ticket"]
    baselines = baseline_results(ticket, tools, rubric, model, port)
    replies = []
    start = monotonic()
    run = investigate(ticket, tools, tool_model(model, port=port, proposals=True, record_response=replies.append),
                      prefetch_jobs=True, verify_escalation=verify_escalation)
    agent_ms = round((monotonic() - start) * 1000, 2)
    try:
        contract_from_reply(replies[-1])
        agent_contract = True
    except MODELS_ERRORS:
        agent_contract = False
    diagnostic, diagnostic_meta = single(model, ticket, run.evidence, tools.cutoff, port)
    return {
        "id": case["id"], "family": case["family"], "model": model,
        **baselines,
        "agent": scored(run.decision, rubric, run.evidence, contract_pass=agent_contract,
                        elapsed_ms=agent_ms, tool_calls=len(run.trace), stop_reason=run.stop_reason,
                        trace=[{"name": step.call.name, "job": step.call.job, "references": step.references}
                               for step in run.trace],
                        raw=[reply["choices"] for reply in replies], **usage(replies)),
        "same_evidence": scored(diagnostic, rubric, run.evidence, tool_calls=len(run.trace),
                                elapsed_ms=round(agent_ms + diagnostic_meta["model_ms"], 2), **diagnostic_meta),
    }


def report(rows, keys, review):
    validate_rows(rows, keys)
    result = summarize(rows, keys, review)
    passed = {method: {case for case, value in result["passed_by_case"].items() if method in value["methods"]}
              for method in METHODS}
    packets = blind_packet(rows, keys)
    families = defaultdict(set)
    for row in rows:
        families[row["family"]].add(row["id"])
    result["paired_families"] = len(families)
    for method in METHODS:
        eligible = [row for row in rows if row[method]["decision"] is not None and
                    row[method].get("stop_reason", "decision") == "decision"]
        result["methods"][method]["pairs_passed"] = sum(
            ids.issubset(passed[method]) for ids in families.values()
        )
        result["methods"][method]["note_review"] = {
            "eligible": len(eligible),
            "passed": sum(not review[packets[(row["id"], method)][0]] for row in eligible),
        }
        result["methods"][method]["stage_passes"] = {
            stage: sum(row[method]["stages"][stage] for row in rows)
            for stage in ("contract", "retrieval", "decision")
        }
    for baseline in ("rules", "fixed"):
        result[f"agent_vs_{baseline}"] = {
            "improved": sorted(passed["agent"] - passed[baseline]),
            "regressed": sorted(passed[baseline] - passed["agent"]),
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5-0.5b-instruct")
    parser.add_argument("--port", type=int, default=18083)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--case", action="append", help="Run selected development cases")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--review-packet", type=Path, help="Show returned notes without method labels")
    output.add_argument("--summarize", type=Path)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    selected = list(development_cases()) if args.development else fresh_cases()
    if args.case:
        if not args.development or args.summarize or args.review_packet:
            parser.error("--case is for targeted development runs")
        selected = [(case, key) for case, key in selected if case["id"] in args.case]
        if set(args.case) != {case["id"] for case, _ in selected}:
            parser.error("Unknown development case")
    if args.summarize or args.review_packet:
        path = args.summarize or args.review_packet
        rows = sorted(map(json.loads, path.read_text().splitlines()), key=lambda row: row["id"])
        keys = {case["id"]: key for case, key in selected}
        if args.review_packet:
            validate_rows(rows, keys)
            unique = dict(blind_packet(rows, keys).values())
            print(json.dumps(sorted(unique.values(), key=lambda note: (note["case"], note["id"])), indent=2))
            return
        if args.review is None:
            parser.error("--summarize requires --review")
        print(json.dumps(report(rows, keys, json.loads(args.review.read_text())), indent=2))
        return
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        pending = [
            executor.submit(paired, case, key, args.model, args.port, verify_escalation=args.development)
            for case, key in selected
        ]
        for ready in as_completed(pending):
            print(json.dumps(ready.result(), default=str), flush=True)


if __name__ == "__main__":
    main()
