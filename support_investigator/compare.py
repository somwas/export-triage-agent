"""Score the two frozen-input baselines; one local llama.cpp generation per decision."""

import argparse
import hashlib
import json
from dataclasses import asdict
from time import monotonic
from urllib.error import URLError
from urllib.request import Request, urlopen

from .baseline import decide, fixed_bundle
from .grading import POINTS, grade
from .single_call import SCHEMA, build_request, decode_decision


def compare(model):
    for point in POINTS:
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
            req = Request("http://127.0.0.1:18080/v1/chat/completions", data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=180) as response:
                raw = json.load(response)
            choice = raw["choices"][0]
            content = choice["message"]["content"]
            row.update(raw=content, input_tokens=raw["usage"]["prompt_tokens"],
                       output_tokens=raw["usage"]["completion_tokens"])
            if choice["finish_reason"] != "stop":
                raise ValueError("Incomplete model output")
            decision = decode_decision(content, records, cutoff)
            row.update(single_call=asdict(decision), model_errors=grade(point, decision, records))
        except (URLError, OSError, ValueError, KeyError, TypeError) as exc:
            row["model_errors"] = [str(exc)]
        row["model_ms"] = round(1000 * (monotonic() - start))
        yield row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5-0.5b-instruct")
    for result in compare(parser.parse_args().model):
        print(json.dumps(result, default=str), flush=True)
