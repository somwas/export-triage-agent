# Held-out evaluation protocol

The author created 30 synthetic tickets with distinct causal mechanisms before running this comparison. They cover scheduling, generation, delivery, visibility, identity and decision-time conflicts. Each has one decision cutoff. Compare the evidence available as of that cutoff. Use the fixed bundle, adaptive tool reads, and the separate rubric as recorded in this directory. The model never receives the rubric, family labels or later records.

Use Qwen2.5-0.5B-Instruct Q4_K_M with llama.cpp b6766, temperature 0 and seed 42. The smaller model keeps a complete CPU run feasible locally. Its SHA-256 is `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`. Verify all four rows per ticket. A transport error, invalid output or guard-triggered handoff remains in the denominator. The 90-second investigation budget and four-read cap apply to the agent.

1. Run deterministic rules on the fixed evidence bundle.
2. Send the identical bundle and ticket to the same local model in one call.
3. Run LangGraph with the model able to choose scoped evidence lookups.
4. Give a fresh single call precisely the records returned to the agent, with no agent decision. Charge the prior agent run when reporting this diagnostic arm's elapsed time, token use and tool reads.

Score an acceptable action, required and visible citations, and the correct deadline using the frozen rubric. Review the material claims in returned notes against the cited evidence and rubric with method labels removed. Include invalid decisions in the all-case denominator. Record premature reruns, wrong job attribution, unsupported diagnoses and missed or avoidable escalations separately.

```sh
llama-server -m qwen2.5-0.5b-instruct-q4_k_m.gguf -a qwen2.5-0.5b-instruct --jinja --port 18082 -t 2 -c 8192 -np 2 -ngl 0
python -m support_investigator.heldout --model qwen2.5-0.5b-instruct --workers 2 > heldout.jsonl
python -m support_investigator.evaluation_review heldout.jsonl > review-packet.json
python -m support_investigator.evaluation_review heldout.jsonl --review evaluations/heldout-v1-review.json
```

Write a fresh review if rerunning generations produces different notes. Post-hoc changes require a new independent set for promotion decisions. Repeats of named tickets are reported separately from the 30-case primary sample.
