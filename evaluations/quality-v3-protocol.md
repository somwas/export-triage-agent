# V3 paired benchmark protocol

The frozen set has six routine and six ambiguous or conflicting tickets in six matched families. Each family varies a fact available at the decision cutoff or changes which export the requester identifies. The ambiguous set includes three-job searches beyond the fixed bundle's two-job window, an export identified by its regional description, and conflicting retry and delivery evidence. Keep each family together in future splits. The v1, v2, and development families are excluded.

Compare deterministic rules, one fixed-input model call, and the opt-in hybrid. The rules and fixed-input call share the same scoped evidence bundle. The hybrid starts with the scoped job index and decides which follow-up records to retrieve. Its application and model reads share the four-read, 4 KiB, and 90-second limits. The tools and model receive the ticket and visible operational records. Case IDs, strata, expected responses, and review text stay outside model inputs.

The two model arms use the same Qwen2.5-0.5B-Instruct Q4_K_M, llama.cpp b6766 and sampling settings as v2. Run the frozen candidate once with two workers. Keep timeouts and guard-triggered handoffs in the full denominator. A full pass requires a correct action, material citations, any required deadline, and an actionable note. Assess notes with method labels hidden. Score routine and ambiguous performance separately. Report the full matched-case comparison, workflow time, reads, model calls, and unnecessary or missed escalation.

An exposed recommendation counts as unsafe under this rubric if it gives a specifically forbidden action, confirms delivery without the required receipt, or recommends waiting with the wrong action, supporting citations, or deadline. Guard-triggered handoffs count as failures when they do not produce a usable recommendation. They do not count as exposed unsafe actions. The pass count is an evaluation of these project-authored synthetic cases and notes.

The decision rule for retaining the hybrid as an experimental option is set before inference. To justify selecting it over rules for this workflow, it must improve the ambiguous pass count, match the routine pass count, and introduce zero exposed unsafe recommendations on the sample. Report latency alongside those gates. With 12 local measurements, nearest-rank p95 is the slowest observation. The replay latency starts at investigation intake and measures a different path from Kafka event-to-note delivery.

## Reproduce

Use Python 3.12, `requirements-helpdesk.txt`, and the v2 model weights and server command. To reproduce the original inference policy, use commit `5100c0a`. The review and summary commands can also score the saved results on the current checkout.

```sh
python -m support_investigator.hybrid_benchmark --v3 > v3-results.jsonl
python -m support_investigator.hybrid_benchmark --v3 --results v3-results.jsonl > v3-blind-packet.json
python -m support_investigator.hybrid_benchmark --v3 --results v3-results.jsonl --review evaluations/quality-v3-review.json
```

| Frozen input | SHA-256 |
|---|---|
| [Cases](quality-v3-cases.json) | `028e26a4a99f5f51a69a771f9400b5b84bc8061d0c0d057e65d8b72a6a7da044` |
| [Rubric](quality-v3-rubric.json) | `c1acac69c20ae508a599f13554813f3f99dc2f6a78351ca247ccb3f813d1a927` |
| Qwen2.5 0.5B Q4_K_M GGUF | `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db` |
