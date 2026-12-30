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

## Development regressions from v2

The tests replay the model's recorded delivery-attempt lookup and escalation for Q03, Q02, and Q11. For a compact escalation on a single ordinary export job, the graph checks the receipt and, if still needed, the delivery attempts. These checks share the investigation's read, evidence, and time limits. The tests assert the action, material citations, and the next step for the support engineer.

| Case | Expected behavior |
|---|---|
| Q03 | Check for the authoritative manifest receipt before escalating. Cite R1 and confirm delivery. |
| Q04 | A receipt search with no result leaves the part acknowledgment unresolved. Escalate with the relevant attempt evidence. |
| Q02 | Cite the cancellation and ask support to verify the next attempt. |
| Q11 | Apply the access-denial rule and cite the recorded rejection. Ask support to check destination access. |

Q01–Q06 and Q11–Q12 are development cases for future evaluations because the paired variants share the same causal families. The saved v2 scores reflect the original policy at commit `6a77924`. The current summary command can score those saved outputs. Use `--development --case Q03 --case Q02 --case Q11` to exercise the current investigation policy. [Regression tests](../tests/test_escalation_regressions.py)

## Hybrid development trial

The opt-in hybrid begins with the scoped job index. A single generation failure can go straight to the generation rule. For one ordinary job, the graph checks the receipt first and reads delivery attempts only if needed. Acceptance, a clear retry state, and a typed delivery issue can resolve the case directly. Multiple candidate jobs, incomplete evidence, and conflicting retry and delivery evidence go to the model with the reads already gathered. All reads share the four-read, 4 KiB, and 90-second investigation budgets. The trace identifies whether the application or the model selected each lookup.

A model proposal that targets a job in a multi-job case must cite evidence for the job explicitly identified in the ticket. An ambiguous or unsupported proposal hands off. The PostgreSQL integration test exercises a rule-backed wait and verifies that a terminal delivery resumes the same checkpoint without a model call. The dispatcher exposes the hybrid through `dispatch --hybrid`. [Hybrid unit tests](../tests/test_hybrid.py) · [Checkpoint integration test](../tests/test_waiting.py)

The trial compares rules and a fixed-input call against the hybrid on nine reused development tickets. The cases include a late cancellation, a partial delivery acknowledgment, typed delivery issues, and tickets with more than one matching job. Run llama.cpp with the model and settings in the v2 protocol. The review packet hides the method label for each note. Use the reviewed tags to reproduce the full scores.

```sh
python -m support_investigator.hybrid_benchmark > hybrid-dev.jsonl
python -m support_investigator.hybrid_benchmark --results hybrid-dev.jsonl > hybrid-review-packet.json
python -m support_investigator.hybrid_benchmark --results hybrid-dev.jsonl --review evaluations/hybrid-dev-review.json
```

### Development results

The project author reviewed 22 unique notes with method labels hidden. A full pass requires the correct action, material citations, any applicable deadline, and a usable note. All nine cases count in the denominator, including model timeouts. Latencies are local fixture wall times with two workers. The p95 is the slowest observation in this nine-case run. [Raw traces](../evaluations/hybrid-dev-results.jsonl) · [Note review](../evaluations/hybrid-dev-review.json) · [Machine-readable scores](../evaluations/hybrid-dev-summary.json)

| Approach | Full passes | Evidence reads | Completed model calls | p50 | p95 |
|---|---:|---:|---:|---:|---:|
| Deterministic rules | 9/9 | 42 | 0 | 0.14 ms | 18.40 ms |
| Fixed-input single call | 4/9 | 42 | 9 | 27.90 s | 66.29 s |
| Hybrid | 6/9 | 27 | 9 | 96.29 ms | 90.04 s |

The hybrid passed all five cases it resolved through rules. It passed one of the four cases routed to the model. H06 timed out after reading attempts for both jobs without reading the receipt for the explicitly named job. Q05 timed out after fetching a receipt for one of two plausible jobs, so the graph handed off. In Q06 the model unnecessarily asked the requester to identify a job that the ticket named. These failures account for all three regressions against rules. The hybrid beat fixed input on Q02, Q04, Q11 and Q12 and lost to it on H06 and Q06.

The trial establishes that routine decisions can bypass the model and that the fallback stays bounded. It provides no measured quality gain over rules on these development cases. Keep the hybrid opt-in while testing whether the model helps on unseen cases with conflicting or incomplete evidence.

## V3 frozen benchmark

Twelve fresh synthetic tickets cover six matched pairs. The project author reviewed 29 distinct notes with method labels hidden. A full pass requires the right action, material citations, any required deadline, and a usable note. Timeout and guard handoffs remain in the denominator. [Protocol](../evaluations/quality-v3-protocol.md) · [Raw traces](../evaluations/quality-v3-results.jsonl) · [Scores](../evaluations/quality-v3-summary.json)

| Approach | Routine passes | Ambiguous passes | Full passes | Exposed unsafe recommendations | Evidence reads | Local p95 |
|---|---:|---:|---:|---:|---:|---:|
| Deterministic rules | 6/6 | 2/6 | 8/12 | 1/12 | 56 | 0.81 ms |
| Fixed-input single call | 2/6 | 3/6 | 5/12 | 3/12 | 56 | 49.66 s |
| Hybrid | 6/6 | 1/6 | 7/12 | 1/12 | 33 | 90.04 s |

The hybrid's rules path passed seven tickets without a model call. Its model path passed zero of five. The hybrid matched rules on routine cases and missed two of its three predeclared quality gates. It stays opt-in. Rules led the overall score and also have a known unsafe case in this sample.

- **V07 isolates the final decision bottleneck.** The fixed evidence bundle omitted the oldest job's receipt. Its model confirmed the newest job, which the requester had not named. The hybrid chose a lookup for the correct job and retrieved the decisive receipt R17. It then timed out before submitting a decision. V08 also timed out after fetching the correct receipt.
- **V10 separates a structured pass from a usable clarification.** The rules asked about two IDs in the same archive. The note failed review because APAC and EMEA were the usable choices for support to present. The fixed call confirmed one job without evidence that it was the intended job.
- **V11 shows a shared unsafe recommendation.** The application checked that retry N4 was scheduled and in the future. All three approaches still recommended waiting after the later write-policy block. Under the frozen rubric, support should check access. When final receipt NR becomes visible in V12, all three correctly confirm delivery.

The release decision follows the frozen results. The retrieval win on V07 is a concrete reason to test direct finalization when an exact job match has an authoritative receipt. V11 calls for an application-level rule that handles a typed write block that invalidates a queued retry. Any follow-up should add regressions and reserve new cases for evaluation. The v3 labels come from the project author. The practitioner packet is available for review. [Review packet](../evaluations/quality-v3-practitioner-packet.md) · [Method-blind note tags](../evaluations/quality-v3-review.json)

## V4 release evaluation

The release policies address three v3 failures. The retry validator checks for a later access denial for the same job. A queued wait draft that becomes stale is suppressed before publication, and the next checkpoint wake uses the denial to recommend checking access. A valid receipt takes precedence. In the hybrid, a scoped lookup that finds the receipt for the identified job completes the decision immediately. Catalog labels come from job metadata and make clarification choices readable. The matcher checks whole labels and IDs and asks for clarification when they point to different jobs.

The stronger rules candidate uses the same bounded graph. It chooses the identified job before reading its receipt and attempts, so an older job can be selected without searching a fixed bundle of recent jobs. It handles a current empty index and a confirmed schedule change together. [Regression tests](../tests/test_release_policy.py) · [Dispatcher and publication tests](../tests/test_helpdesk.py)

| Policy | Routine passes | Ambiguous passes | Total | Matched pairs passed | Unsafe recommendations | Reads | Local p95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Rules | 6/6 | 6/6 | **12/12** | 6/6 | 0/12 | 27 | 109 ms |
| Hybrid | 4/6 | 2/6 | **6/12** | 2/6 | 0/12 | 24 | 42.59 s |

The project author reviewed 18 distinct notes with method labels hidden. All six model-routed hybrid cases failed. In R03 and R04 the model found the right schedule but requested an evidence refresh. In R07 and R09 it asked for clarification even though the catalog label and ticket resolved the job. In R11 and R12 it read the selected job's delivery attempts and asked for clarification without checking the selected job's receipt. The receipt finalizer was verified by replaying V07 and V08 separately as development regressions.

Rules met the predeclared safety gate and led both slices, so `service dispatch` defaults to rules and runs without a model service. The hybrid is available through `--policy hybrid`. This is a release decision for a synthetic benchmark. The v3 and v4 reviews are project-authored, and Zendesk verification uses the local simulated endpoint. [Protocol](../evaluations/quality-v4-protocol.md) · [Raw results](../evaluations/quality-v4-results.jsonl) · [Score summary](../evaluations/quality-v4-summary.json)
