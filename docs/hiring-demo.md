# Hiring demo

Export Triage Agent investigates missing scheduled exports. A support engineer gets one next action supported by scoped operational records. A validated retry wait can survive a process restart and update the same case from a delivery event or deadline.

## Four-minute walkthrough

From a clean checkout with Python 3.12:

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements-agent.txt
.venv/bin/python -m support_investigator.demo
```

| Run | What to show |
|---|---|
| **Confirmed receipt** | The scripted model finds E17 and requests a receipt. Open R7 in the trace. It supports confirming destination acceptance. A human decides what to send to the customer. |
| **Ambiguous export** | The same ticket yields two plausible jobs. The scripted model asks which destination the customer expected, citing both job records. Show how that avoids investigating the wrong delivery. |
| **Recorded model failure** | The real development model found A2 and submitted a wait with a null deadline. Replay the original tool calls and submitted decision. The graph rejects the unbounded wait and hands the visible evidence to support. |

The first two runs exercise the graph with scripted choices. The third replays the stored output of a real Qwen2.5-1.5B-Instruct run. All three work without a paid key or a running model server. [Original two-ticket trace](../evaluations/development-agent-comparison.jsonl)

For the interview walkthrough, install the helpdesk requirements and replay a real wait decision followed by the same failed model output before and after the receipt guard.

```sh
.venv/bin/python -m pip install -r requirements-helpdesk.txt
.venv/bin/python -m support_investigator.demo --decision-review
```

H28 shows the runtime choice. The model selected the delivery-attempt lookup and cited P1. The application verified that P1 was visible and active at the cutoff, then rendered the 02:30 UTC deadline. Q03 shows what changed after a real failure. The model read a partial acknowledgment and escalated. The same recorded proposal now triggers one scoped receipt check, which finds R1 and corrects the recommendation. The output labels which tool calls came from the model and which came from the application. [Regression tests](../tests/test_escalation_regressions.py)

Continue with the local integration test to show process recovery, parallel event and deadline handling, and a lost acknowledgment that resolves to one existing private note.

```sh
docker compose up -d --wait postgres
.venv/bin/python -m pip install -r requirements-helpdesk.txt
export TRIAGE_TEST_DSN=postgresql://postgres:localdev@127.0.0.1:15432/postgres
.venv/bin/python -m unittest discover -s tests -p test_waiting.py -k killed_worker -v
.venv/bin/python -m unittest discover -s tests -p test_helpdesk.py -k event_deadline -v
```

## What changed after a failure

A support-confirmed clarification was rejected with HTTP 422 on commit `ef94691`. The original investigation therefore kept its clarification draft even after the operator supplied the missing fact. The revised flow authenticates and deduplicates the clarification by comment ID, queues the same case for another lookup, and suppresses the older unposted draft. This changes the next decision based on newly confirmed context. [Fix and recovery tests](https://github.com/somwas/export-triage-agent/commit/5c2bb69)

To reproduce the before and after, run the same integration test against the old and current code in separate directories. The test uses disposable database schemas.

```sh
before=$(mktemp -d)
python_path="$PWD/.venv/bin/python"
git archive ef94691 | tar -x -C "$before"
cp tests/test_helpdesk.py "$before/tests/"
(cd "$before" && "$python_path" -m unittest discover -s tests -p test_helpdesk.py -k clarification -v)
"$python_path" -m unittest discover -s tests -p test_helpdesk.py -k clarification -v
```

The old checkout fails with `422 != 202`. The current checkout accepts the reply once, preserves the case ID, and records the next decision as a new revision. The full suite also checks that genuine retry waits still publish and resolve. This fix addresses the workflow defect. The separate model failure remains in the benchmark record.

## One real model decision to discuss

Use H28 from the held-out run. The ticket says, “The destination replied that it received too many requests.” At the 02:06 UTC cutoff, the available lookup types were job search, schedule history, delivery attempts, and delivery receipts. The model tried schedule history, found nothing, searched for jobs, found J1, and requested its delivery attempts. Those returned the HTTP 429 record A1 and the retry record P1. It chose to wait until **02:30 UTC**, citing J1 and P1. [Recorded H28 and evidence](../evaluations/heldout-v1-results.jsonl)

- **Why it was allowed.** The account was bound before tool execution. The delivery lookup could only target a job the model had seen. The application checked that P1 was visible and that the submitted deadline matched a future retry. The model could read evidence and propose an action. The publisher owns private-note writes, and support owns any customer response.
- **How it was evaluated.** H28 passed the structured checks. The note only restated the throttling and omitted the next action, so it failed human note review. In the development replay, a different proposal to wait omitted its deadline entirely. The graph rejected it and handed the observed evidence to support.
- **What a single call would change.** Giving the same 0.5B model exactly the agent's H28 evidence produced an invalid result. Across all 30 tickets, both the agent and the same-evidence single call scored 0/30 after review. The test showed a difference in how the model investigated, with no demonstrated gain in usable decisions. Rules scored 17/30. On H19 they used a receipt correctly after a sender timeout. On H20 they recommended waiting on an already canceled retry.

The follow-up H28 trace shows the fix. The graph prefetched the job index, the model selected the delivery-attempt lookup, and the model proposed waiting on P1. Application code derived the 02:30 UTC deadline and rendered the next action. In the fresh benchmark, Q01 and Q02 extend that demo. The model waits when the retry is active, then escalates when cancellation is visible. The Q02 escalation cites the right record but fails note review because it never tells support to verify the next attempt. [Follow-up traces and results](quality-improvement.md)

The support-engineer workflow is a project hypothesis. The casebook models an engineer opening the job, schedule, delivery attempt and receipt records before writing an internal recommendation. It has yet to be validated with a practitioner. Explain which tradeoffs you owned and can defend from the code and the before-and-after test above. [Casebook](support-investigation-casebook.md) · [Held-out evaluation](heldout-evaluation.md)

## What the fresh benchmark changed

Open V07 in the raw v3 trace. The ticket names C17, and the model chooses its receipt lookup and retrieves R17. This is a case where adaptive retrieval reaches evidence omitted by the fixed bundle. The model then times out and the graph hands off. The fixed-input model instead confirms C19. Use the case to explain why the evaluation tracks evidence retrieval and successful recommendations separately.

Across v3, the hybrid used 33 evidence reads versus 56 for fixed input. It matched rules at 6/6 routine passes and scored 1/6 on ambiguous cases, compared with 2/6 for rules. V11 exposed the same unsafe wait recommendation in all three approaches. The hybrid remains opt-in. [Raw v3 trace](../evaluations/quality-v3-results.jsonl) · [V3 results and limitations](quality-improvement.md#v3-frozen-benchmark)

The v4 follow-up makes V11 and V12 paired regressions. Once an access block is visible, support gets a check-access instruction. If the receipt is visible, support gets confirmation. The V07 and V08 replays verify that the receipt can finalize the decision without another model turn. On fresh v4 cases, the rules dispatcher passed 12/12 and the hybrid passed 6/12. Use this to explain the default selection and the value of keeping the model path measurable. [V4 release decision](quality-improvement.md#v4-release-evaluation)

## Freshness and recovery to demonstrate

Use D02 to explain when advice expires. At 02:06 the draft advises waiting for a retry due at 02:10 UTC. At the deadline the system rechecks the delivery store. A receipt already committed there can resolve the case before the notification reaches the worker. If the result remains unknown at the deadline, the case escalates. The publisher rechecks the case revision and suppresses a queued wait draft if its deadline is past or a terminal result is available.

Show the Kafka test with a duplicate after the broker acknowledgment and a consumer interrupted before committing its offset. It ends with one terminal revision and one private note. The late, missing and lost-acknowledgment tests each exercise a separate recovery path. Keep the **30-second provisional event-to-note target** separate from the per-case retry deadline and use the timing report for the actual measured setup. [Kafka trace and timing](kafka-tracing.md) · [Recovery results](recovery-and-timing.md)

The hybrid simulation published 12 of 12 private notes through real Kafka, PostgreSQL and the Zendesk HTTP adapter with a simulated endpoint. Each case recorded a wait revision and a terminal revision. The measured event-to-note p95 was 2.33 seconds with one-second polling delays at each stage. [Simulation samples](../evaluations/hybrid-kafka-timing.json)

## Architecture

```mermaid
flowchart LR
    Z[Zendesk ticket] -->|Signed webhook| API[FastAPI intake]
    API --> P[(PostgreSQL cases and revisions)]
    E[Export service] --> O[(Delivery outbox and evidence)]
    P --> D[Dispatch worker]
    O --> R[Outbox relay]
    R --> K[Kafka]
    K --> C[Delivery consumer]
    C --> G[LangGraph investigation]
    D -->|Intake and deadlines| G
    G -->|Scoped read-only tools| O
    G -->|Checkpoint and revision| P
    P --> N[Private-note publisher]
    N -->|Version-checked internal note| Z
    Z -->|Private marker reconciliation| N
```

The model chooses among bounded read-only lookups. Application code verifies the account, citations and wait deadline. PostgreSQL commits the checkpoint and decision together, and a case-row lock serializes competing callbacks. The publisher reconciles ambiguous writes using a durable marker.

## What a hiring team can verify

| Implementation stages | Evidence |
|---|---|
| 1–2 · Casebook and replay | [Timestamped cases and grading examples](support-investigation-casebook.md) |
| 3–4 · Operational evidence and baselines | [PostgreSQL evidence path and first evaluation](../README.md#exercise-the-postgresql-evidence-path) |
| 5–6 · Bounded agent and durable waiting | [Agent replay](../README.md#run-the-bounded-langgraph-agent) and [restart test](../README.md#verify-durable-waiting) |
| 7–8 · Helpdesk integration and recovery | [Kafka replay and OpenTelemetry trace](kafka-tracing.md), [race and timing results](recovery-and-timing.md), and [Zendesk sandbox instructions](zendesk-sandbox.md) |
| 9 · Held-out evaluation | [Frozen 30-ticket benchmark](heldout-evaluation.md), [18-ticket follow-up](quality-improvement.md), [12-ticket v3 benchmark](quality-improvement.md#v3-frozen-benchmark), and [v4 release evaluation](quality-improvement.md#v4-release-evaluation) |
| 10 · Hiring demo | The three replays and failure reproduction above |

**Résumé wording supported by the artifacts**

> Built a LangGraph support investigator with account-scoped evidence tools and Kafka-triggered resumption from PostgreSQL checkpoints. Verified one terminal decision and one simulated Zendesk note across duplicate delivery and consumer restart.
>
> Built a paired benchmark for missing-export triage. Turned a stale retry and a missed receipt into regressions. Selected deterministic dispatch after rules passed 12/12 fresh synthetic cases versus 6/12 for the hybrid.

The benchmark does not estimate support time saved or production accuracy. Local timing used a simulated Zendesk endpoint. A live Zendesk sandbox run requires authorized configuration.
