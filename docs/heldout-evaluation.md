# Held-out decisions

The comparison includes 30 synthetic tickets, one decision per ticket, with a distinct recorded causal family for each. The freeze precedes inference. A model sees the ticket and account-scoped evidence available at the specified cutoff. The separate grading key records acceptable actions, required evidence and supported deadlines. Related development fixtures remain outside this sample. Both the family labels and the acceptance criteria were authored for this project.

Four arms share the same decision contract. Rules and the fixed-input model read the same evidence bundle. The agent selects its reads. The diagnostic single call receives exactly the agent's returned evidence without its answer. All model arms use the same Qwen2.5-0.5B-Instruct weights. The local model is a CPU-friendly candidate whose results describe this stack and prompt configuration.

A pass requires the correct action, material citations visible at the cutoff, a supported wait deadline when applicable, and a usable note. Returned notes were reviewed against the rubric with method labels hidden by a single project reviewer. Guard-triggered handoffs and invalid or missing outputs stay in the denominator. The reviewer did not independently validate this rubric with support practitioners.

The diagnostic arm reports the latency and tokens of retrieving its evidence through the full prior agent run. Prompt and completion tokens count completed model responses. Local inference has zero billed inference fees and an unmeasured host cost.

## Results

| Method | Passed after note review | Structured checks passed | No valid recommendation | p50 | p95 |
|---|---:|---:|---:|---:|---:|
| Rules | 17/30 | 18/30 | 0/30 | 0.04 ms | 0.28 ms |
| Fixed-input model | 0/30 | 0/30 | 29/30 | 12.63 s | 39.23 s |
| LangGraph agent | 0/30 | 1/30 | 28/30 | 22.04 s | 31.62 s |
| Single call over agent evidence | 0/30 | 0/30 | 28/30 | 32.73 s | 56.65 s |

The agent used 79 evidence reads versus 112 for each fixed-bundle arm. It generated 109 model responses and consumed 65,051 prompt tokens and 3,545 output tokens. The fixed-input model produced 30 responses using 12,530 prompt and 2,682 output tokens. The diagnostic arm used 139 responses, 76,180 prompt tokens and 6,099 output tokens including the preceding agent runs.

The fixed-input model frequently supplied a deadline for an action that could not wait (22/30). Agent guards rejected 26 outputs and handed off after the tool budget on two cases. The reviewed agent output escalated 16 of the 18 cases where the rubric allowed no escalation. The rules missed two of seven cases requiring escalation and escalated unnecessarily in three of 18. The summary lists the eligible counts for each observed error type, plus paired outcomes by case.

### Paired examples

- **H19, sender timeout with destination acceptance.** Rules used the receipt to confirm the destination accepted the file. The agent retrieved the receipt but failed to return a valid recommendation. The single-call diagnosis over the same observations also failed the rubric. In this case fetching the right records was insufficient.
- **H28, destination throttling.** The agent selected the correct next action, retry reference and deadline. Its private note only restated that the destination throttled requests. The note review failed it because support could not read the next action from the note.
- **H20, canceled retry.** Rules told support to wait on a superseded retry. The case demonstrates why the rules also need human review and better cancellation coverage before increasing automation.

Use the rules for the tested narrow, evidence-backed drafts while keeping support review. This benchmark supports keeping the model-driven workflow experimental. The model received a meaningful opportunity to select evidence and had no measured quality advantage. A stronger model or revised output contract would require a fresh set of cases for promotion decisions.

[Protocol](../evaluations/heldout-v1-protocol.md) · [Raw paired results](../evaluations/heldout-v1-results.jsonl) · [Method-blind review labels](../evaluations/heldout-v1-review.json) · [Counts and paired outcomes](../evaluations/heldout-v1-summary.json)

The two separate repeats, H06 and H19, returned the same decisions and structured failure tags for all four methods. The repeats used one client worker and stay outside the primary denominator. [Repeat results](../evaluations/heldout-v1-repeats.jsonl)
