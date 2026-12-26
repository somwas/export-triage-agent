"""Local llama.cpp chat API and native tool calling for offline investigations."""

import json
from urllib.request import Request, urlopen


def chat(body, timeout, *, port=18080):
    request = Request(f"http://127.0.0.1:{port}/v1/chat/completions",
                      data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def tool_model(model, *, port=18080, record_response=None):
    from .agent import JOB_TOOLS, TOOL_DESCRIPTIONS, ToolCall
    from .replay import Job
    from .single_call import SCHEMA, evidence_json

    def choose(ticket, cutoff, evidence, trace, timeout):
        by_ref = {record.reference: record for record in evidence}
        jobs = [record.reference for record in evidence if isinstance(record, Job)]
        completed = {step.call for step in trace}
        functions = []
        for name, description in TOOL_DESCRIPTIONS.items():
            if name in JOB_TOOLS:
                available = [job for job in jobs if ToolCall(name, job) not in completed]
                if not available:
                    continue
                properties = {"job": {"type": "string", "enum": available}}
            elif ToolCall(name) in completed:
                continue
            else:
                properties = {}
            functions.append({
                "name": name, "description": description,
                "parameters": {"type": "object", "properties": properties,
                               "required": list(properties), "additionalProperties": False},
            })
        functions.append({
            "name": "submit_decision",
            "description": "Finish when evidence supports one action. Cite evidence IDs. "
                           "Use null deadline unless waiting for a cited future retry.",
            "parameters": SCHEMA,
        })
        lookups = [
            {"tool": step.call.name, "job": step.call.job,
             "result": evidence_json(tuple(by_ref[ref] for ref in step.references))}
            for step in trace
        ]
        messages = [
            {"role": "system", "content": (
                "Investigate a missing export. Use one function per turn. Start by searching jobs. "
                "If there is no job, look for schedule changes. For a found job, inspect delivery "
                "attempts and receipts as needed. Stop with one supported support action. "
                "For wait, copy the cited retry's due value. For other actions use null deadline."
            )},
            {"role": "user", "content": json.dumps(
                {"ticket": ticket, "as_of": cutoff.isoformat(), "completed_lookups": lookups}, default=str
            )},
        ]
        raw = chat({"model": model, "messages": messages,
                    "tools": [{"type": "function", "function": function} for function in functions],
                    "tool_choice": "required", "temperature": 0, "seed": 42, "max_tokens": 256},
                   timeout, port=port)
        if record_response is not None:
            record_response(raw)
        choice = raw["choices"][0]
        calls = choice["message"].get("tool_calls") or []
        if len(calls) != 1 or choice["finish_reason"] != "tool_calls":
            raise ValueError("Expected one complete tool call")
        function = calls[0]["function"]
        if function["name"] == "submit_decision":
            return function["arguments"]
        args = json.loads(function["arguments"])
        if not isinstance(args, dict) or set(args) - {"job"} or ("job" in args and not isinstance(args["job"], str)):
            raise ValueError("Invalid tool arguments")
        return ToolCall(function["name"], args.get("job"))

    return choose
