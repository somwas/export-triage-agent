"""Replay scripted paths and recorded model decisions without a model server."""

import argparse
import json
from pathlib import Path

from .agent import ToolCall, investigate
from .cases import SCENARIOS
from .evidence import FixtureTools
from .retry_case import case_time
from .single_call import TICKET

EVALUATIONS = Path(__file__).resolve().parents[1] / "evaluations"


def answer(action, note, references):
    return json.dumps({"action": action, "note": note, "references": references, "deadline": None})


def replay(scenario, turns):
    model_turns = iter(turns)
    tools = FixtureTools(SCENARIOS[scenario], "Atlas", case_time("02:06"))
    return investigate(TICKET, tools, lambda *args: next(model_turns))


def recorded_turns(choices):
    for response in choices:
        call = response[0]["message"]["tool_calls"][0]["function"]
        if call["name"] == "submit_decision":
            yield call["arguments"]
        else:
            yield ToolCall(call["name"], json.loads(call["arguments"]).get("job"))


def recorded_retry_turns():
    with (EVALUATIONS / "development-agent-comparison.jsonl").open() as recorded:
        retry = next(row for row in map(json.loads, recorded) if row["scenario"] == "retry")
    return recorded_turns(response["choices"] for response in retry["agent_model_responses"])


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


def decision_review():
    from .heldout import tools_at_cutoff
    from .quality_benchmark import development_cases

    cases = {case["id"]: case for case, _ in development_cases()}
    runs = (
        ("H28", "quality-v2-development.jsonl", "H28 · Model chooses a supported retry wait", True),
        ("Q03", "quality-v2-results.jsonl", "Q03 · Recorded model misses the receipt", False),
        ("Q03", "quality-v2-results.jsonl", "Q03 · Application checks the receipt before escalation", True),
    )
    for case_id, filename, title, guard in runs:
        case = cases[case_id]
        with (EVALUATIONS / filename).open() as records:
            row = next(row for row in map(json.loads, records) if row["id"] == case_id)
        turns = recorded_turns(row["agent"]["raw"])
        result = investigate(case["ticket"], tools_at_cutoff(case), lambda *args: next(turns),
                             prefetch_jobs=True, verify_escalation=guard)
        yield title, case["ticket"], result


def print_run(title, run):
    print(f"\n{title}")
    by_ref = {record.reference: record for record in run.evidence}
    for step in run.trace:
        argument = f"({step.call.job})" if step.call.job else "()"
        print(f"  [{step.source}] {step.call.name}{argument}")
        for ref in step.references:
            print(f"    {ref}  {by_ref[ref].observation}")
        if not step.references:
            print("    No matching records")
    print(f"  Decision  {run.decision.action} ({run.stop_reason})")
    print(f"  Note      {run.decision.note}")
    print(f"  Evidence  {', '.join(run.decision.references)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decision-review", action="store_true", help="Replay the recorded H28 and Q03 decisions")
    args = parser.parse_args()
    if args.decision_review:
        for title, ticket, run in decision_review():
            print(f"\n{ticket}")
            print_run(title, run)
    else:
        print(TICKET)
        for title, run in demonstrate():
            print_run(title, run)


if __name__ == "__main__":
    main()
