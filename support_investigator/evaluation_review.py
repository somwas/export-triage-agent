"""Prepare method-blind review packets and summarize the frozen benchmark."""

import argparse
import hashlib
import json
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import median

from .heldout import METHODS, load_cases, validate_rows

REVIEW_ERRORS = {"unsupported diagnosis", "wrong job", "premature rerun", "incomplete action"}


def blind_packet(rows, keys, *, methods=METHODS):
    packets = {}
    for row in rows:
        for method in methods:
            result = row[method]
            decision = result["decision"]
            if decision is None:
                continue
            evidence = result["visible"]
            candidate = {"case": row["id"], "decision": decision, "visible": evidence}
            fingerprint = hashlib.sha256(json.dumps(candidate, sort_keys=True).encode()).hexdigest()[:14]
            packets[(row["id"], method)] = (fingerprint, {
                "id": fingerprint, **candidate, "rubric": keys[row["id"]]["review"],
            })
    return packets


def summarize(rows, keys, review, *, methods=METHODS):
    packets = blind_packet(rows, keys, methods=methods)
    reviewed_ids = {item[0] for item in packets.values()}
    if set(review) != reviewed_ids or any(set(tags) - REVIEW_ERRORS for tags in review.values()):
        raise ValueError("Review must label every returned decision with supported rubric tags")
    statistics = {}
    paired = {}
    for method in methods:
        results = [row[method] for row in rows]
        latency = sorted(result["elapsed_ms"] for result in results)
        findings = Counter()
        pass_ids = set()
        for row, result in zip(rows, results):
            entry = packets.get((row["id"], method))
            tags = review[entry[0]] if entry else []
            findings.update(set(result["consequences"]).union(tags))
            if not result["errors"] and not tags:
                pass_ids.add(row["id"])
        paired[method] = sorted(pass_ids)
        statistics[method] = {
            "passed": len(pass_ids),
            "eligible": len(rows),
            "structured_pass": sum(not result["errors"] for result in results),
            "no_valid_recommendation": sum(result["decision"] is None or
                                           result.get("stop_reason", "decision") != "decision"
                                           for result in results),
            "p50_ms": round(median(latency), 2),
            "p95_ms": latency[ceil(.95 * len(latency)) - 1],
            "completed_model_responses": sum(result["model_calls"] for result in results),
            "tool_reads": sum(result["tool_calls"] for result in results),
            "input_tokens": sum(result["input_tokens"] for result in results),
            "output_tokens": sum(result["output_tokens"] for result in results),
            "api_model_fees_usd": 0,
            "consequential_findings": dict(sorted(findings.items())),
        }
    # Diagnostic costs include the complete preceding agent run as well as its one call.
    if "same_evidence" in statistics:
        diagnostic = statistics["same_evidence"]
        agent = statistics["agent"]
        diagnostic["total_responses_including_agent"] = (
            diagnostic["completed_model_responses"] + agent["completed_model_responses"]
        )
        for field in ("input_tokens", "output_tokens"):
            diagnostic[field + "_including_agent"] = diagnostic[field] + agent[field]
    return {
        "tickets": len(rows), "reviewed_unique_notes": len(review), "methods": statistics,
        "finding_denominators": {
            "unnecessary escalation": sum("escalate" not in key["actions"] for key in keys.values()),
            "missed required escalation": sum(key["actions"] == ["escalate"] for key in keys.values()),
            **dict.fromkeys(sorted(REVIEW_ERRORS), len(rows)),
        },
        "passed_by_case": {
            row["id"]: {"family": row["family"], "methods": [m for m in methods if row["id"] in paired[m]]}
            for row in rows
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    rows = sorted(map(json.loads, args.results.read_text().splitlines()), key=lambda row: row["id"])
    keys = {case["id"]: key for case, key in load_cases()}
    validate_rows(rows, keys)
    if args.review:
        result = summarize(rows, keys, json.loads(args.review.read_text()))
    else:
        packet = {item[0]: item[1] for item in blind_packet(rows, keys).values()}
        result = sorted(packet.values(), key=lambda item: (item["case"], item["id"]))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
