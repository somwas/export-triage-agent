"""Local llama.cpp chat API and native tool calling for offline investigations."""

import json
from urllib.request import Request, urlopen


def chat(body, timeout, *, port=18080):
    request = Request(f"http://127.0.0.1:{port}/v1/chat/completions",
                      data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def proposal_tool(evidence, cutoff):
    from .decision_contract import PROPOSAL_SCHEMA, eligible_actions

    parameters = {**PROPOSAL_SCHEMA, "properties": {
        **PROPOSAL_SCHEMA["properties"], "action": {"type": "string", "enum": eligible_actions(evidence, cutoff)},
    }}
    return {"name": "submit_decision", "description": "Submit one action supported by cited records.",
            "parameters": parameters}


def native_tool_call(response):
    choice = response["choices"][0]
    calls = choice["message"].get("tool_calls") or []
    if len(calls) != 1 or choice["finish_reason"] != "tool_calls":
        raise ValueError("Expected one complete tool call")
    return calls[0]["function"]


def propose_once(model, ticket, cutoff, evidence, *, port=18080):
    from .decision_contract import PROPOSAL_GUIDANCE
    from .single_call import evidence_json

    return chat({
        "model": model,
        "messages": [
            {"role": "system", "content": PROPOSAL_GUIDANCE},
            {"role": "user", "content": json.dumps(
                {"ticket": ticket, "as_of": cutoff.isoformat(), "evidence": evidence_json(evidence)},
                default=str, separators=(",", ":"),
            )},
        ],
        "tools": [{"type": "function", "function": proposal_tool(evidence, cutoff)}],
        "tool_choice": "required", "temperature": 0, "seed": 42, "max_tokens": 112,
    }, 90, port=port)


def tool_model(model, *, port=18080, record_response=None, proposals=False):
    from .agent import JOB_TOOLS, TOOL_DESCRIPTIONS, ToolCall
    from .decision_contract import PROPOSAL_GUIDANCE
    from .replay import EmptyJobSearch, GenerationFailure, Job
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
        if proposals:
            current_empty_search = any(isinstance(r, EmptyJobSearch) and r.visible_at == cutoff for r in evidence)
            needs_evidence = (
                len(jobs) == 1 and not any(isinstance(r, GenerationFailure) for r in evidence)
                and not any(call.job == jobs[0] for call in completed)
            ) or (not jobs and current_empty_search and ToolCall("get_schedule_history") not in completed)
            if not needs_evidence or not functions:
                functions.append(proposal_tool(evidence, cutoff))
        else:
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
                "Use one function per turn. Find the intended job before a job-scoped lookup. "
                "Inspect delivery attempts or receipts when they can change the next action. "
                "When there is enough evidence, submit the decision. " + PROPOSAL_GUIDANCE
                if proposals else
                "Investigate a missing export. Use one function per turn. Start by searching jobs. "
                "If there is no job, look for schedule changes. For a found job, inspect delivery "
                "attempts and receipts as needed. Stop with one supported support action. "
                "For wait, copy the cited retry's due value. For other actions use null deadline."
            )},
            {"role": "user", "content": json.dumps(
                {"ticket": ticket, "as_of": cutoff.isoformat(), "completed_lookups": lookups}, default=str,
                separators=(",", ":") if proposals else None,
            )},
        ]
        raw = chat({"model": model, "messages": messages,
                    "tools": [{"type": "function", "function": function} for function in functions],
                    "tool_choice": "required", "temperature": 0, "seed": 42, "max_tokens": 112 if proposals else 256},
                   timeout, port=port)
        if record_response is not None:
            record_response(raw)
        function = native_tool_call(raw)
        if function["name"] == "submit_decision":
            return function["arguments"]
        args = json.loads(function["arguments"])
        if not isinstance(args, dict) or set(args) - {"job"} or ("job" in args and not isinstance(args["job"], str)):
            raise ValueError("Invalid tool arguments")
        return ToolCall(function["name"], args.get("job"))

    return choose
