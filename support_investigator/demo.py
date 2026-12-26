"""Replay two scripted paths and one recorded model failure without a model server."""

import json
from pathlib import Path

from .agent import ToolCall, investigate
from .cases import SCENARIOS
from .evidence import FixtureTools
from .retry_case import case_time
from .single_call import TICKET


def answer(action, note, references):
    return json.dumps({"action": action, "note": note, "references": references, "deadline": None})


def replay(scenario, turns):
    model_turns = iter(turns)
    tools = FixtureTools(SCENARIOS[scenario], "Atlas", case_time("02:06"))
    return investigate(TICKET, tools, lambda *args: next(model_turns))


def recorded_retry_turns():
    path = Path(__file__).resolve().parents[1] / "evaluations/development-agent-comparison.jsonl"
    with path.open() as recorded:
        retry = next(row for row in map(json.loads, recorded) if row["scenario"] == "retry")
    for response in retry["agent_model_responses"]:
        call = response["choices"][0]["message"]["tool_calls"][0]["function"]
        if call["name"] == "submit_decision":
            yield call["arguments"]
        else:
            yield ToolCall(call["name"], json.loads(call["arguments"]).get("job"))


def demonstrate():
    yield "Confirmed receipt · scripted", replay("delivered", [
        ToolCall("find_export_jobs"), ToolCall("get_delivery_receipt", "E17"),
        answer("confirm_delivery", "Ask Finance to check its destination. Its sink accepted E17.", ["E17", "R7"]),
    ])
    yield "Ambiguous export · scripted", replay("ambiguous", [
        ToolCall("find_export_jobs"),
        answer("clarify", "Ask whether the customer expected the Finance or Operations export.", ["E31", "E32"]),
    ])
    yield "Missing retry deadline · recorded model", replay("retry", recorded_retry_turns())


def main():
    print(TICKET)
    for title, run in demonstrate():
        print(f"\n{title}")
        by_ref = {record.reference: record for record in run.evidence}
        for step in run.trace:
            argument = f"({step.call.job})" if step.call.job else "()"
            print(f"  {step.call.name}{argument}")
            for ref in step.references:
                print(f"    {ref}  {by_ref[ref].observation}")
            if not step.references:
                print("    No matching records")
        print(f"  Decision  {run.decision.action} ({run.stop_reason})")
        print(f"  Note      {run.decision.note}")
        print(f"  Evidence  {', '.join(run.decision.references)}")


if __name__ == "__main__":
    main()
