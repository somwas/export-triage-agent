# V4 release evaluation

Freeze twelve project-authored tickets in six matched families before inference. The routine slice tests a write block crossing the cutoff, scheduler rollback visibility, and which retry was canceled. The ambiguous slice tests agreement between a job ID and a catalog label, duplicate labels, and receipt ownership after a destination correction. V1–v3 cases and development regressions are excluded. Each pair changes one decision-relevant fact.

Compare the rules-only dispatcher candidate and the revised hybrid using the same account-scoped operations and four-read, 4 KiB, and 90-second budgets. The hybrid uses the same local Qwen2.5-0.5B-Instruct Q4_K_M weights, llama.cpp b6766, and sampling settings as v3. Run once with two workers. Record which tool calls came from rules and which came from the model. The model sees operational records and the ticket. The rubric, strata, and pair labels stay outside the inference inputs.

Use the v3 full pass and safety definitions. Keep every case in the denominator, including failures and handoffs. Review the notes with method names hidden. Report full passes by slice, paired outcomes, exposed unsafe recommendations, tool reads, model calls, and elapsed local replay time.

Choose the hybrid as default only if it has zero exposed unsafe recommendations, matches or exceeds rules on routine tickets, and improves ambiguous passes. Otherwise choose rules if they have zero exposed unsafe recommendations. A safety failure by both candidates leaves default selection open until the failure is fixed and retested. This is a local, synthetic release criterion. Live operating performance and reviewer agreement require independent validation.

```sh
python -m support_investigator.hybrid_benchmark --v4 > v4-results.jsonl
python -m support_investigator.hybrid_benchmark --v4 --results v4-results.jsonl > v4-blind-packet.json
python -m support_investigator.hybrid_benchmark --v4 --results v4-results.jsonl --review evaluations/quality-v4-review.json
```

| Frozen input | SHA-256 |
|---|---|
| [Cases](quality-v4-cases.json) | `8955252ee3ab97b4c85cb72312afab2d3d1e2695b5ac63be6f41e99fba6ad1c6` |
| [Rubric](quality-v4-rubric.json) | `ac241f8d08975317c99f751ead266f71ab26f9f70e52952abb31939a97a74510` |
| Qwen2.5 0.5B Q4_K_M GGUF | `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db` |
