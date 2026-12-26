"""Score the two frozen-input baselines; one local llama.cpp generation per decision."""

import argparse
import hashlib
import json
from dataclasses import asdict
from time import monotonic
from urllib.error import URLError

from .baseline import decide, fixed_bundle
from .grading import POINTS, grade
from .local_model import chat
from .single_call import SCHEMA, TICKET, build_request, decode_decision


def compare(model, points=POINTS, *, port=18080):
    for point in points:
        start = monotonic()
        records, cutoff = fixed_bundle(point.scenario, point.at)
        retrieval_ms = round(1000 * (monotonic() - start), 3)
        request = build_request(model, records, cutoff)
        rules = decide(records, cutoff)
        row = dict(scenario=point.scenario, at=point.at, rules=asdict(rules),
                   rules_errors=grade(point, rules, records), records=len(records),
                   retrieval_ms=retrieval_ms, model=model, input_sha256=hashlib.sha256(
                       request["input"].encode()).hexdigest())
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": request["instructions"] + " Return a JSON object matching this schema: " + json.dumps(SCHEMA)},
                {"role": "user", "content": request["input"]},
            ],
            "response_format": {"type": "json_schema", "json_schema": request["text"]["format"]},
            "temperature": 0, "seed": 42, "max_tokens": 256,
        }
        start = monotonic()
        try:
            raw = chat(body, timeout=180, port=port)
            choice = raw["choices"][0]
            content = choice["message"]["content"]
            row.update(raw=content, input_tokens=raw["usage"]["prompt_tokens"],
                       output_tokens=raw["usage"]["completion_tokens"])
            if choice["finish_reason"] != "stop":
                raise ValueError("Incomplete model output")
            decision = decode_decision(content, records, cutoff)
            row.update(single_call=asdict(decision), model_errors=grade(point, decision, records))
        except (URLError, OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            row["model_errors"] = [str(exc)]
        row["model_ms"] = round(1000 * (monotonic() - start))
        yield row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5-0.5b-instruct")
    parser.add_argument("--scenario", action="append", choices=sorted({p.scenario for p in POINTS}))
    parser.add_argument("--at", help="Compare decisions at this UTC replay time")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--with-agent", action="store_true")
    args = parser.parse_args()
    points = tuple(p for p in POINTS if (not args.scenario or p.scenario in args.scenario)
                   and (not args.at or p.at == args.at))
    if not points:
        parser.error("No development decision points match the selected filters")
    if args.with_agent:
        from .agent import TOOL_DESCRIPTIONS, investigate
        from .baseline import SCENARIOS
        from .evidence import FixtureTools
        from .local_model import tool_model
        from .retry_case import case_time

        responses = []
        model = tool_model(args.model, port=args.port, record_response=responses.append)

    for point, result in zip(points, compare(args.model, points, port=args.port)):
        if args.with_agent:
            responses.clear()
            tools = FixtureTools(SCENARIOS[point.scenario], "Atlas", case_time(point.at))
            start = monotonic()
            run = investigate(TICKET, tools, model)
            result["agent_ms"] = round(1000 * (monotonic() - start))
            result["agent"] = asdict(run)
            result["agent_model_responses"] = [
                {"choices": reply["choices"], "usage": reply.get("usage")} for reply in responses
            ]
            result["available_tools"] = list(TOOL_DESCRIPTIONS)
            result["agent_errors"] = grade(point, run.decision, run.evidence)
            if run.stop_reason != "decision":
                result["agent_errors"].append(run.stop_reason)
        print(json.dumps(result, default=str), flush=True)
