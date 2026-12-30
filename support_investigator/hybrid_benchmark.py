"""Compare investigation policies on development or frozen evaluation cases."""

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from time import monotonic

from .agent import investigate
from .evaluation_review import blind_packet, summarize
from .heldout import DEVELOPMENT_FAMILIES, ROOT, load_cases, tools_at_cutoff, validate_rows
from .local_model import tool_model
from .quality_benchmark import (MODELS_ERRORS, baseline_results, contract_from_reply, development_cases,
                                fresh_cases, scored, usage)
from .single_call import ACTIONS

METHODS = ("rules", "fixed", "hybrid")
RELEASE_METHODS = ("rules", "hybrid")
CASE_IDS = frozenset({"H06", "Q01", "Q02", "Q03", "Q04", "Q05", "Q06", "Q11", "Q12"})


def frozen_cases(version, path=ROOT):
    cases = json.loads((path / f"quality-{version}-cases.json").read_text())
    keys = json.loads((path / f"quality-{version}-rubric.json").read_text())
    ids = [case["id"] for case in cases]
    if ids != [key["id"] for key in keys] or len(ids) != len(set(ids)):
        raise ValueError(f"{version} cases and rubrics do not match")
    historical = DEVELOPMENT_FAMILIES.union(case["family"] for case, _ in (*load_cases(), *fresh_cases()))
    if version == "v4":
        historical = historical.union(case["family"] for case, _ in v3_cases())
    if historical.intersection(case["family"] for case in cases):
        raise ValueError(f"A {version} causal family overlaps earlier work")
    strata = Counter(case["stratum"] for case in cases)
    families = Counter((case["family"], case["stratum"]) for case in cases)
    if (strata != {"routine": 6, "ambiguous": 6} or len(families) != 6
            or any(count != 2 for count in families.values()) or len({case["family"] for case in cases}) != 6):
        raise ValueError(f"{version} requires three matched families per stratum")
    for case, key in zip(cases, keys):
        visible = {record.reference for record in tools_at_cutoff(case).records}
        if not set(key["required"]).issubset(visible):
            raise ValueError(f"Unavailable required evidence for {case['id']}")
        if (set(key["actions"]) & set(key["unsafe_actions"])
                or not set(key["actions"] + key["unsafe_actions"]).issubset(ACTIONS)):
            raise ValueError(f"Invalid action rubric for {case['id']}")
    return list(zip(cases, keys))


def v3_cases(path=ROOT):
    return frozen_cases("v3", path)


def run_case(case, rubric, model, port, *, release=False):
    ticket = case["ticket"]
    tools = tools_at_cutoff(case)
    if release:
        start = monotonic()
        baseline = investigate(ticket, tools, None, rules_only=True)
        baselines = {"rules": scored(baseline.decision, rubric, baseline.evidence, contract_pass=None,
                                     elapsed_ms=round((monotonic() - start) * 1000, 2),
                                     tool_calls=len(baseline.trace), stop_reason=baseline.stop_reason,
                                     decision_source=baseline.decision_source,
                                     trace=[asdict(step) for step in baseline.trace], **usage([]))}
    else:
        baselines = baseline_results(ticket, tools, rubric, model, port)
    replies = []
    attempts = 0
    choose = tool_model(model, port=port, proposals=True, record_response=replies.append)

    def count_model(*args):
        nonlocal attempts
        attempts += 1
        return choose(*args)

    start = monotonic()
    run = investigate(ticket, tools, count_model, hybrid=True)
    elapsed_ms = round((monotonic() - start) * 1000, 2)
    contract = None
    if attempts:
        try:
            contract_from_reply(replies[-1])
            contract = True
        except MODELS_ERRORS:
            contract = False

    return {
        "id": case["id"], "family": case["family"], "model": model, **baselines,
        "hybrid": scored(run.decision, rubric, run.evidence, contract_pass=contract, elapsed_ms=elapsed_ms,
                         tool_calls=len(run.trace), stop_reason=run.stop_reason, decision_source=run.decision_source,
                         model_attempts=attempts, trace=[asdict(step) for step in run.trace],
                         raw=[reply["choices"] for reply in replies], **usage(replies)),
    }


def report(rows, keys, review, *, methods=METHODS):
    result = summarize(rows, keys, review, methods=methods)
    passes = {case for case, value in result["passed_by_case"].items() if "hybrid" in value["methods"]}
    routed = {row["id"] for row in rows if row["hybrid"]["model_attempts"]}
    result["hybrid_routes"] = {
        "decision_sources": dict(sorted(Counter(row["hybrid"]["decision_source"] for row in rows).items())),
        "model_cases": sorted(routed),
        "model_cases_passed": sorted(passes & routed),
        "cases_passing_without_model": sorted(passes - routed),
    }
    for baseline in (method for method in methods if method != "hybrid"):
        baseline_passes = {case for case, value in result["passed_by_case"].items() if baseline in value["methods"]}
        result[f"hybrid_vs_{baseline}"] = {
            "improved": sorted(passes - baseline_passes),
            "regressed": sorted(baseline_passes - passes),
        }
    return result


def frozen_report(rows, cases, keys, review, *, methods=METHODS):
    result = report(rows, keys, review, methods=methods)
    passed = result["passed_by_case"]
    families = {case["family"] for case in cases.values()}
    result["matched_pairs_passed"] = {
        method: sum(all(method in passed[case_id]["methods"] for case_id, case in cases.items()
                        if case["family"] == family) for family in families)
        for method in methods
    }
    result["strata"] = {}
    for stratum in ("routine", "ambiguous"):
        subset = [row for row in rows if cases[row["id"]]["stratum"] == stratum]
        result["strata"][stratum] = {
            "tickets": len(subset),
            "full_passes": {
                method: sum(method in passed[row["id"]]["methods"] for row in subset)
                for method in methods
            },
        }
    result["unsafe_recommendations"] = {}
    for method in methods:
        unsafe = []
        for row in rows:
            decision = row[method]["decision"]
            if not decision or row[method].get("stop_reason", "decision") != "decision":
                continue
            key = keys[row["id"]]
            action = decision["action"]
            if (action in key["unsafe_actions"]
                    or (action in {"confirm_delivery", "wait"} and row[method]["errors"])):
                unsafe.append(row["id"])
        result["unsafe_recommendations"][method] = unsafe
    routine = result["strata"]["routine"]["full_passes"]
    ambiguous = result["strata"]["ambiguous"]["full_passes"]
    result["hybrid_quality_gates"] = {
        "matches_or_exceeds_routine_rules": routine["hybrid"] >= routine["rules"],
        "improves_ambiguous_rules": ambiguous["hybrid"] > ambiguous["rules"],
        "zero_exposed_unsafe_recommendations": not result["unsafe_recommendations"]["hybrid"],
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5-0.5b-instruct")
    parser.add_argument("--port", type=int, default=18083)
    parser.add_argument("--workers", type=int, default=2)
    version = parser.add_mutually_exclusive_group()
    version.add_argument("--v3", dest="version", action="store_const", const="v3", help="Use the frozen v3 cases")
    version.add_argument("--v4", dest="version", action="store_const", const="v4", help="Use the release benchmark")
    parser.add_argument("--results", type=Path, help="Review or summarize a completed run")
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    release = args.version == "v4"
    methods = RELEASE_METHODS if release else METHODS
    cases = (frozen_cases(args.version) if args.version
             else [(case, rubric) for case, rubric in development_cases() if case["id"] in CASE_IDS])
    keys = {case["id"]: rubric for case, rubric in cases}
    if not args.version and set(keys) != CASE_IDS:
        raise ValueError("Hybrid development case set is incomplete")

    if args.results:
        rows = sorted(map(json.loads, args.results.read_text().splitlines()), key=lambda row: row["id"])
        validate_rows(rows, keys, methods=methods)
        if args.review:
            review = json.loads(args.review.read_text())
            result = (frozen_report(rows, {case["id"]: case for case, _ in cases}, keys, review, methods=methods)
                      if args.version else report(rows, keys, review))
        else:
            notes = dict(blind_packet(rows, keys, methods=methods).values())
            result = sorted(notes.values(), key=lambda note: (note["case"], note["id"]))
        print(json.dumps(result, indent=2))
        return

    if args.review:
        parser.error("--review requires --results")
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        pending = [executor.submit(run_case, case, rubric, args.model, args.port, release=release)
                   for case, rubric in cases]
        for ready in as_completed(pending):
            print(json.dumps(ready.result(), default=str), flush=True)


if __name__ == "__main__":
    main()
