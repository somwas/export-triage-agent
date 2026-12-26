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

## Architecture

```mermaid
flowchart LR
    Z[Zendesk ticket] -->|Signed webhook| API[FastAPI intake]
    API --> P[(PostgreSQL cases and revisions)]
    E[Export service] --> O[(Delivery outbox and evidence)]
    P --> D[Dispatch worker]
    O --> D
    D --> G[LangGraph investigation]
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
| 7–8 · Helpdesk integration and recovery | [Race and timing results](recovery-and-timing.md) and [Zendesk sandbox instructions](zendesk-sandbox.md) |
| 9 · Held-out evaluation | [Frozen 30-ticket benchmark](heldout-evaluation.md) |
| 10 · Hiring demo | The three replays and failure reproduction above |

**Résumé wording supported by the artifacts**

> Built a LangGraph support investigator that reads account-scoped export evidence and resumes from PostgreSQL checkpoints on delivery events or deadlines. Verified recovery and one-note publication in a simulated helpdesk. On 30 synthetic held-out tickets, rules passed 17 reviews and the tested model approaches passed none.

The benchmark does not estimate support time saved or production accuracy. Local timing used a simulated Zendesk endpoint. A live Zendesk sandbox run requires authorized configuration.
