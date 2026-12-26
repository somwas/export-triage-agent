"""Bounded LangGraph investigation using the same evidence tools as the baselines."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from time import monotonic
from typing import TypedDict
from urllib.error import HTTPError, URLError

from langgraph.graph import END, START, StateGraph

from .baseline import Decision
from .evidence import EvidenceTools
from .replay import Job, Receipt, Record, Retry, snapshot
from .single_call import decode_decision, evidence_json
from .telemetry import record

TOOL_DESCRIPTIONS = {
    "find_export_jobs": "Search overnight jobs. Returns matching export jobs or the search coverage.",
    "get_schedule_history": "Look up account schedule and destination changes.",
    "get_delivery_attempts": "Read attempts and any pending retry for a job found by the job search.",
    "get_delivery_receipt": "Check whether the destination accepted a job found by the job search.",
}
JOB_TOOLS = {"get_delivery_attempts", "get_delivery_receipt"}


@dataclass(frozen=True)
class ToolCall:
    name: str
    job: str | None = None


@dataclass(frozen=True)
class ToolStep:
    call: ToolCall
    references: tuple[str, ...]


@dataclass(frozen=True)
class Investigation:
    decision: Decision
    evidence: tuple[Record, ...]
    trace: tuple[ToolStep, ...]
    stop_reason: str


Model = Callable[[str, datetime, tuple[Record, ...], tuple[ToolStep, ...], float], ToolCall | str]


class State(TypedDict, total=False):
    trace: tuple[ToolStep, ...]
    evidence: tuple[Record, ...]
    selection: ToolCall | str
    decision: Decision
    stop_reason: str


def investigate(
    ticket: str,
    tools: EvidenceTools,
    model: Model,
    *,
    max_lookups: int = 4,
    evidence_bytes: int = 4096,
    timeout: float = 90,
    clock: Callable[[], float] = monotonic,
) -> Investigation:
    """Run a single decision; the caller supplies trusted account and time scope."""
    if max_lookups < 0 or evidence_bytes < 0 or timeout <= 0:
        raise ValueError("Investigation limits must be positive (zero lookups or evidence allowed)")
    cutoff = tools.cutoff
    expires_at = clock() + timeout

    def choose(state: State) -> State:
        remaining = expires_at - clock()
        if remaining <= 0:
            return {"stop_reason": "timeout"}
        try:
            record("model_call", lookups=len(state["trace"]))
            try:
                selection = model(ticket, cutoff, state["evidence"], state["trace"], remaining)
            except HTTPError as error:
                remaining = expires_at - clock()
                retry_after = error.headers.get("Retry-After") if error.headers else None
                if error.code != 429 or remaining <= 0 or retry_after not in (None, "0"):
                    raise
                record("model_call", lookups=len(state["trace"]), retry=True)
                selection = model(ticket, cutoff, state["evidence"], state["trace"], remaining)
        except TimeoutError:
            return {"stop_reason": "timeout"}
        except (URLError, OSError, ValueError, KeyError, TypeError, IndexError):
            return {"stop_reason": "timeout" if clock() >= expires_at else "model_error"}
        return {"selection": selection} if clock() < expires_at else {"stop_reason": "timeout"}

    def route(state: State) -> str:
        if state.get("stop_reason"):
            return "handoff"
        return "lookup" if isinstance(state["selection"], ToolCall) else "validate"

    def lookup(state: State) -> State:
        call = state["selection"]
        assert isinstance(call, ToolCall)
        if len(state["trace"]) >= max_lookups:
            return {"stop_reason": "tool_budget"}
        if call.name not in TOOL_DESCRIPTIONS:
            return {"stop_reason": "invalid_tool"}
        if call.name in JOB_TOOLS:
            known_jobs = {r.reference for r in state["evidence"] if isinstance(r, Job)}
            if call.job not in known_jobs:
                return {"stop_reason": "invalid_tool"}
            args = (call.job,)
        elif call.job is None:
            args = ()
        else:
            return {"stop_reason": "invalid_tool"}
        try:
            batch = getattr(tools, call.name)(*args)
        except Exception:
            # Database and service errors must leave the investigation in a reviewable state.
            return {"stop_reason": "lookup_error"}
        if clock() >= expires_at:
            return {"stop_reason": "timeout"}
        if (not isinstance(batch, tuple) or not all(isinstance(record, Record) for record in batch)
                or batch != snapshot(batch, tools.account, cutoff)):
            return {"stop_reason": "invalid_evidence"}
        step = ToolStep(call, tuple(r.reference for r in batch))
        trace = (*state["trace"], step)
        evidence = tuple({r.reference: r for r in (*state["evidence"], *batch)}.values())
        # Count repeated tool results against the evidence limit as well.
        by_ref = {record.reference: record for record in evidence}
        encoded = json.dumps([
            {"call": asdict(step.call),
             "result": evidence_json(tuple(by_ref[ref] for ref in step.references))}
            for step in trace
        ], default=str).encode()
        if len(encoded) > evidence_bytes:
            return {"stop_reason": "evidence_budget"}
        return {"trace": trace, "evidence": evidence}

    def validate(state: State) -> State:
        evidence = state["evidence"]
        try:
            decision = decode_decision(state["selection"], evidence, cutoff)
            if not decision.references and decision.action not in {"escalate", "refresh"}:
                raise ValueError("Decision requires evidence")
            if decision.action == "wait":
                retry_jobs = {r.job for r in evidence if isinstance(r, Retry)
                              and r.reference in decision.references and r.due == decision.deadline}
                if any(isinstance(r, Receipt) and r.job in retry_jobs for r in evidence):
                    raise ValueError("Delivery is already confirmed")
        except (ValueError, KeyError, TypeError):
            return {"stop_reason": "invalid_decision"}
        return {"decision": decision, "stop_reason": "decision"}

    def finish_route(state: State) -> str:
        return END if "decision" in state else "handoff"

    def handoff(state: State) -> State:
        references = tuple(r.reference for r in state["evidence"])
        return {"decision": Decision(
            "escalate", "The investigation could not verify a next action. Ask support to review the export status.",
            references
        )}

    graph = StateGraph(State)
    graph.add_node("choose", choose)
    graph.add_node("lookup", lookup)
    graph.add_node("validate", validate)
    graph.add_node("handoff", handoff)
    graph.add_edge(START, "choose")
    graph.add_conditional_edges("choose", route, ["lookup", "validate", "handoff"])
    graph.add_conditional_edges("lookup", lambda s: "handoff" if s.get("stop_reason") else "choose",
                                ["handoff", "choose"])
    graph.add_conditional_edges("validate", finish_route, [END, "handoff"])
    graph.add_edge("handoff", END)
    state = graph.compile().invoke({"trace": (), "evidence": ()},
                                   {"recursion_limit": 2 * max_lookups + 5})
    return Investigation(state["decision"], state["evidence"], state["trace"], state["stop_reason"])
