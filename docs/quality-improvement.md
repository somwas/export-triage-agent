# Decision quality improvements

The original 30-ticket evaluation stays available. Its fixed-input model returned 29 of 30 invalid outputs, including 22 with an unexpected deadline. The agent passed structured checks on H28, but the note only repeated the throttling symptom. The rules in H20 recommended waiting on a canceled retry. These cases are now development regressions. [Original evaluation](heldout-evaluation.md)

## Changes and verification

- A proposal consists of an action and evidence references. The application looks up the cited active retry, derives its deadline, and writes the next-action line. H28 now renders “Wait for retry P1 until 02:30 UTC.”
- A cancellation or supersession is an explicit evidence record. The action validator, rules and publisher recheck the current retry state. The H20 regression verifies that the rules hand off and that the graph rejects a stale wait. The publication test covers cancellation after a valid draft was already queued.
- Updated rules use typed generation and delivery issues when present. They also honor an explicitly named job reference in a multi-job ticket. The fixed model and rules read the same bundle.
- The revised agent reads the job index as a shared step, then chooses the remaining evidence lookups at runtime. For an ordinary single-job case it must read job-specific evidence before proposing a decision. The model chooses an action from the same proposal contract used by the fixed and same-evidence calls. The schema offers only actions whose prerequisites are present in the visible records, with escalation always available. The decision validator still checks the exact citations used for a wait or confirmation.
- Evaluation records contract validity, retrieval of decisive evidence, action correctness and note review separately. Timeouts, bad proposals and tool budget handoffs still count in the full denominator.

The larger 1.5B probe timed out on the first completed development case under the investigation budget before job-index prefetch was added. The small model is used for the complete CPU comparison. This run measures the revised contract and the role of adaptive lookup. It cannot isolate an improvement from model size. [Larger-model probe](../evaluations/quality-v2-larger-model-probe.jsonl) · [Frozen v2 protocol](../evaluations/quality-v2-protocol.md)

## Development traces

H28 shows a decision the model made at runtime. The graph prefetched the account’s job index, then the model chose to read delivery attempts for J1. Given a visible active retry, the model proposed `wait` and cited P1. The validator accepted the citation and rendered the next action with the canonical deadline. H20 exercises the opposite outcome. The cancellation removes wait from the action menu and forces a handoff if a model still proposes it.

H19 shows the cost of a poor lookup choice. The fixed-input call cited receipt R1 and correctly recommended verifying destination acceptance. The agent read delivery attempts and missed R1. An independent call given those same partial records also failed to confirm delivery. The compact proposal made the failure visible as missing evidence even though the model returned a syntactically valid tool call. [Final development traces](../evaluations/quality-v2-development.jsonl)

## Fresh benchmark results

All four approaches ran on the same 18 synthetic tickets across nine counterfactual pairs. A full pass required the correct action, material citations, any applicable deadline, and a usable note. The project author reviewed 51 unique notes with method labels hidden. Note usability is shown for returned decisions, excluding guard-triggered handoffs. Full scores count every ticket. [Raw results](../evaluations/quality-v2-results.jsonl) · [Note review](../evaluations/quality-v2-review.json) · [Machine-readable scores](../evaluations/quality-v2-summary.json)

| Approach | Valid proposal | Decisive evidence retrieved | Structured decision pass | Usable returned note | Full pass | Both variants passed |
|---|---:|---:|---:|---:|---:|---:|
| Deterministic rules | N/A | 18/18 | 18/18 | 18/18 | **18/18** | 9/9 |
| Fixed-input single call | 18/18 | 18/18 | 11/18 | 9/17 | **9/18** | 2/9 |
| LangGraph agent | 16/18 | 15/18 | 7/18 | 7/16 | **6/18** | 2/9 |
| Single call on agent evidence | 18/18 | 15/18 | 9/18 | 7/17 | **7/18** | 1/9 |

| Approach | Evidence reads | Completed model calls | Local p95 |
|---|---:|---:|---:|
| Deterministic rules | 68 | 0 | 4.44 ms |
| Fixed-input single call | 68 | 18 | 28.40 s |
| LangGraph agent | 46 | 44 | 90.07 s |
| Single call on agent evidence | 46 | 62 including the preceding agent run | 113.31 s including the preceding agent run |

The agent used 22 fewer evidence reads than fixed input. It passed one ticket the fixed call failed (Q09) and failed four tickets the fixed call passed (Q03, Q06, Q17, Q18). It escalated 7 of the 16 tickets that did not require escalation. Two agent runs timed out. These timings describe the local CPU replay. The rules latency measures an in-memory bundle and rule evaluation.

- **Retrieval failure, Q03.** The agent stopped after delivery attempts and skipped the authoritative manifest receipt. The same-evidence call also failed to verify acceptance. The fixed call had the receipt and passed.
- **Decision failure, Q11.** All three model arms saw the typed access denial and still chose escalation. The rules told support to check destination access. More evidence would not address that observed decision error.
- **Usability failure, Q02.** A visible cancellation removed the wait option. The agent cited the cancellation and correctly escalated, but its generic note did not tell support to verify the next attempt. It passed structured evaluation and failed note review.
- **Agent-only win over the fixed call, Q09.** The agent cited the generation failure cleanly. The fixed and same-evidence calls chose the same action but cited a destination label as if it were an evidence ID. All approaches had the decisive record, and the rules also passed.

For these cases, the evidence supports using deterministic rules for the known typed outcomes and keeping the agent as an evaluated alternative. The follow-up set is small, synthetic and authored within the project. It does not establish production accuracy or a causal improvement over the original 30-ticket run. Cancellation is covered with replay records and PostgreSQL insertion tests. The controlled export service has no operator cancellation event source. [Original evaluation](heldout-evaluation.md) · [Protocol and reproduction](../evaluations/quality-v2-protocol.md)
