# Compact-proposal benchmark protocol

Treat the original held-out run as historical evidence. H06, H19, H20 and H28 are now development cases. H20's cancellation is represented as a typed operational record in the development regression. The first v2 evaluation uses 18 previously unrated synthetic cases in nine counterfactual pairs. Each pair changes a decision-relevant fact. Keep a pair together in any future split and count the two tickets separately from the number of independent families. The grading rubric and family labels are excluded from model inputs.

The four arms are updated deterministic rules, one fixed-input call, the LangGraph agent, and one independent call on precisely the records the agent fetched. The first two arms share the same materialized bundle. The agent starts with the same account-scoped job index and can choose subsequent lookups within the four-read and 4 KiB limits. The same-evidence arm inherits the agent's retrieval work. Both single-call arms and the agent use identical weights, seed, sampling settings and action schema. The compact schema contains the proposed action and cited references. All three model arms use the same function to compute the available actions from their visible evidence. Escalation remains available, while waiting requires an active retry to have been retrieved. Application code validates visibility, verifies supported retry and receipt references, and renders the next action. The model does not supply a deadline or the final note.

Report the response contract, retrieval of each material reference, validated action with citations and deadline, and note review separately. Every ticket stays in the primary denominator, including invalid proposals, timeouts and guard-triggered handoffs. A pass requires a supported, usable recommendation. Review returned notes with method labels hidden. Report wins and regressions against both rules and the fixed-input call, and count the number of pairs where both variants passed. The review is a project-author assessment, with practitioner review pending.

Use local Qwen2.5-0.5B-Instruct Q4_K_M with llama.cpp b6766 for the v2 comparison. A larger 1.5B development probe on H06 used the pre-prefetch graph and timed out at the agent limit. The primary v2 model stays small for a complete reproducible CPU comparison. This evaluates the contract and investigation policy while keeping model weights fixed across primary arms. The first compact-contract development run led to clearer evidence-to-action guidance and the minimum lookup before submission. Another development probe still proposed waiting without a retry, which led to the evidence-conditioned action menu. The last development check focused on unsupported waits and the useful-wait case. No fresh-case results informed these changes. [First development run](quality-v2-first-development.jsonl) · [Guidance probe](quality-v2-guidance-probe.jsonl) · [Final development check](quality-v2-development.jsonl)

```sh
llama-server -m qwen2.5-0.5b-instruct-q4_k_m.gguf -a qwen2.5-0.5b-instruct --jinja --port 18083 -t 2 -c 8192 -np 2 -ngl 0
python -m support_investigator.quality_benchmark --development --case H19 --case H28 > quality-dev.jsonl
python -m support_investigator.quality_benchmark > quality-v2.jsonl
python -m support_investigator.quality_benchmark --review-packet quality-v2.jsonl > quality-review-packet.json
python -m support_investigator.quality_benchmark --summarize quality-v2.jsonl --review evaluations/quality-v2-review.json
```

The separate held-out sample and contract changes prevent a direct causal comparison with the original benchmark. Local CPU wall times and completed token counts are recorded. The p95 uses the nearest rank, which is the slowest result in a sample of 18. Hosted charges were zero, and host compute cost was unmeasured.

| Frozen input | SHA-256 |
|---|---|
| [Cases](quality-v2-cases.json) | `b67aae8a1b6055ca1808d77d20d5eddf4636ff8c7f1ef1fa555f7260b9302c53` |
| [Rubric](quality-v2-rubric.json) | `ab3313dae663b3ea6167cf397561ce13435701484cda93f40927ed9210043ae8` |
| Qwen2.5 0.5B Q4_K_M GGUF | `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db` |
