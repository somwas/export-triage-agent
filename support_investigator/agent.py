"""Bounded LangGraph investigation using the same evidence tools as the baselines."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from time import monotonic
from typing import TypedDict
from urllib.error import HTTPError, URLError

from langgraph.graph import END, START, StateGraph

from .baseline import Decision, decide, identify_job
from .decision_contract import decode_investigation_decision
from .evidence import EvidenceTools
from .replay import (DeliveryFact, DeliveryIssue, EmptyJobSearch, GenerationFailure, Job, Receipt, Record, Retry,
                     RetryDisposition, active_retry, snapshot)
from .single_call import evidence_json
from .telemetry import record

TOOL_DESCRIPTIONS = {
    "find_export_jobs": "Search overnight jobs. Returns matching export jobs or the search coverage.",
    "get_schedule_history": "Look up account schedule and destination changes.",
    "get_delivery_attempts": "Read attempts and any pending retry for a job found by the job search.",
    "get_delivery_receipt": "Check whether the destination accepted a job found by the job search.",
}
JOB_TOOLS = {"get_delivery_attempts", "get_delivery_receipt"}
JOB_ACTIONS = {"check_access", "confirm_delivery", "inspect_generation", "verify_destination", "wait"}


@dataclass(frozen=True)
class ToolCall:
    name: str
    job: str | None = None


@dataclass(frozen=True)
class ToolStep:
    call: ToolCall
    references: tuple[str, ...]
    source: str = "model"


@dataclass(frozen=True)
class Investigation:
    decision: Decision
    evidence: tuple[Record, ...]
    trace: tuple[ToolStep, ...]
    stop_reason: str
    decision_source: str = "agent"


Model = Callable[[str, datetime, tuple[Record, ...], tuple[ToolStep, ...], float], ToolCall | str]


class State(TypedDict, total=False):
    trace: tuple[ToolStep, ...]
    evidence: tuple[Record, ...]
    selection: ToolCall | str
    decision: Decision
    stop_reason: str
    decision_source: str


def investigate(
    ticket: str,
    tools: EvidenceTools,
    model: Model | None,
    *,
    max_lookups: int = 4,
    prefetch_jobs: bool = False,
    verify_escalation: bool = True,
    hybrid: bool = False,
    rules_only: bool = False,
    evidence_bytes: int = 4096,
    timeout: float = 90,
    clock: Callable[[], float] = monotonic,
) -> Investigation:
    """Run a single decision; the caller supplies trusted account and time scope."""
    if max_lookups < 0 or evidence_bytes < 0 or timeout <= 0:
        raise ValueError("Investigation limits must be positive (zero lookups or evidence allowed)")
    if rules_only and hybrid:
        raise ValueError("Choose one investigation policy")
    cutoff = tools.cutoff
    expires_at = clock() + timeout
    rules_first = hybrid or rules_only
    prefetch_jobs = prefetch_jobs or rules_first

    def choose(state: State) -> State:
        assert model is not None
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

    def lookup(state: State, *, source: str = "model") -> State:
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
        if clock() >= expires_at:
            return {"stop_reason": "timeout"}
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
        if prefetch_jobs and call.name == "find_export_jobs" and not state["trace"]:
            source = "prefetch"
        step = ToolStep(call, tuple(r.reference for r in batch), source)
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
        update: State = {"trace": trace, "evidence": evidence}
        if hybrid and source == "model" and call.name == "get_delivery_receipt":
            jobs = [r for r in evidence if isinstance(r, Job)]
            target = jobs[0] if len(jobs) == 1 else identify_job(ticket, jobs)
            if target and target.reference == call.job and any(
                isinstance(r, Receipt) and r.job == target.reference for r in batch
            ):
                decision = decide(evidence, cutoff, ticket=ticket)
                if decision.action == "confirm_delivery":
                    return {**update, "decision": decision, "decision_source": "guard", "stop_reason": "decision"}
        return update

    def verify_delivery_evidence(state: State, job: Job, *, source: str) -> State:
        for name in ("get_delivery_receipt", "get_delivery_attempts"):
            if any(isinstance(r, Receipt) and r.job == job.reference for r in state["evidence"]):
                break
            call = ToolCall(name, job.reference)
            if any(step.call == call for step in state["trace"]):
                continue
            record("application_evidence_lookup", tool=name, source=source)
            state = {**state, **lookup({**state, "selection": call}, source=source)}
            if state.get("stop_reason"):
                break
        return state

    def review_rules(state: State) -> State:
        evidence = state["evidence"]
        jobs = [r for r in evidence if isinstance(r, Job)]
        job = jobs[0] if len(jobs) == 1 else identify_job(ticket, jobs)
        if rules_only and not jobs and any(isinstance(r, EmptyJobSearch) and r.visible_at == cutoff for r in evidence):
            state = {**state, **lookup({**state, "selection": ToolCall("get_schedule_history")}, source="rules")}
        if hybrid and len(jobs) > 1 and job is None and all(r.label for r in jobs):
            decision = decide(evidence, cutoff, ticket=ticket)
            return {**state, "decision": decision, "decision_source": "rules", "stop_reason": "decision"}
        if hybrid and len(jobs) != 1:
            return {}
        if job and not isinstance(job, GenerationFailure):
            state = verify_delivery_evidence(state, job, source="rules")
        if state.get("stop_reason"):
            return state
        evidence = state["evidence"]
        decision = decide(evidence, cutoff, ticket=ticket)
        if rules_only or decision.action in {"confirm_delivery", "inspect_generation"}:
            return {**state, "decision": decision, "decision_source": "rules", "stop_reason": "decision"}

        assert job is not None
        facts = [r for r in evidence if isinstance(r, DeliveryFact) and r.job == job.reference]
        categories = {r.category for r in facts if isinstance(r, DeliveryIssue)}
        if len(categories) + bool(active_retry(evidence, job.reference, cutoff)) > 1:
            return state
        retries = {r.reference: r.visible_at for r in facts if isinstance(r, Retry)}
        retry_changed = any(isinstance(r, RetryDisposition) and r.retry in retries
                            and retries[r.retry] <= r.visible_at for r in facts)
        if decision.action in JOB_ACTIONS or (decision.action == "escalate" and retry_changed):
            return {**state, "decision": decision, "decision_source": "rules", "stop_reason": "decision"}
        return state

    def validate(state: State) -> State:
        try:
            decision = decode_investigation_decision(state["selection"], state["evidence"], cutoff)
        except (ValueError, KeyError, TypeError):
            return {"stop_reason": "invalid_decision"}
        evidence = state["evidence"]
        jobs = [r for r in evidence if isinstance(r, Job)]
        compact = "deadline" not in json.loads(state["selection"])
        if (hybrid or compact) and len(jobs) > 1 and decision.action in JOB_ACTIONS:
            job = identify_job(ticket, jobs)
            if job is None:
                return {"stop_reason": "ambiguous_job"}
            cited_jobs = {r.reference if isinstance(r, Job) else r.job for r in evidence
                          if isinstance(r, (Job, DeliveryFact)) and r.reference in decision.references}
            if cited_jobs != {job.reference}:
                return {"stop_reason": "invalid_decision"}
        if verify_escalation and decision.action == "escalate" and compact:
            if len(jobs) == 1 and not isinstance(jobs[0], GenerationFailure):
                state = verify_delivery_evidence(state, jobs[0], source="guard")
                if state.get("stop_reason"):
                    return state
                supported = decide(state["evidence"], cutoff)
                if supported.action == "escalate" or (
                    not hybrid and supported.action in {"confirm_delivery", "check_access"}
                ):
                    decision = supported
        return {**state, "decision": decision, "stop_reason": "decision"}

    def finish_route(state: State) -> str:
        return END if "decision" in state else "handoff"

    def handoff(state: State) -> State:
        references = tuple(r.reference for r in state["evidence"])
        return {"decision_source": "handoff", "decision": Decision(
            "escalate", "The investigation could not verify a next action. Ask support to review the export status.",
            references
        )}

    graph = StateGraph(State)
    graph.add_node("choose", choose)
    graph.add_node("lookup", lookup)
    graph.add_node("validate", validate)
    graph.add_node("handoff", handoff)
    graph.add_edge(START, "lookup" if prefetch_jobs else "choose")
    graph.add_conditional_edges("choose", route, ["lookup", "validate", "handoff"])
    if rules_first:
        def after_lookup(state: State) -> str:
            if state.get("stop_reason"):
                return finish_route(state)
            return "rules" if state["trace"][-1].source == "prefetch" else "choose"

        def after_rules(state: State) -> str:
            if not state.get("stop_reason"):
                return "choose"
            return finish_route(state)

        graph.add_node("rules", review_rules)
        graph.add_conditional_edges("lookup", after_lookup, [END, "handoff", "rules", "choose"])
        graph.add_conditional_edges("rules", after_rules, ["handoff", END, "choose"])
    else:
        graph.add_conditional_edges("lookup", lambda s: "handoff" if s.get("stop_reason") else "choose",
                                    ["handoff", "choose"])
    graph.add_conditional_edges("validate", finish_route, [END, "handoff"])
    graph.add_edge("handoff", END)
    initial: State = {"trace": (), "evidence": ()}
    if prefetch_jobs:
        initial["selection"] = ToolCall("find_export_jobs")
    state = graph.compile().invoke(initial, {"recursion_limit": 2 * max_lookups + 5 + int(rules_first)})
    return Investigation(state["decision"], state["evidence"], state["trace"], state["stop_reason"],
                         state.get("decision_source", "agent"))
