# Export Triage Agent

Export Triage Agent investigates missing scheduled exports and drafts evidence-backed private support notes. LangGraph selects account-scoped lookups. PostgreSQL checkpoints let an investigation resume on a delivery event or deadline.

## Quick demo

Run two scripted investigations and replay a real model failure without an API key or model server:

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements-agent.txt
.venv/bin/python -m support_investigator.demo
```

- [Hiring walkthrough and architecture](docs/hiring-demo.md)
- [Held-out benchmark](docs/heldout-evaluation.md)
- [Decision quality improvements](docs/quality-improvement.md)
- [V3 paired benchmark](docs/quality-improvement.md#v3-frozen-benchmark)
- [V4 release evaluation](docs/quality-improvement.md#v4-release-evaluation)
- [Recovery and timing](docs/recovery-and-timing.md)
- [Kafka recovery and OpenTelemetry tracing](docs/kafka-tracing.md)

## Run the replay

From the repository root with Python 3.12:

```sh
python -m support_investigator.retry_case
python -m support_investigator.retry_case --missing-outcome
```

At 02:10 UTC the successful replay shows receipt R8. Event V8 appears two seconds later. In the missing-outcome replay the attempt remains unconfirmed. Both scenarios run locally using the Python standard library.

## Compare investigation decisions

Run the rules baseline on the same ticket at intake or at its retry deadline:

```sh
python -m support_investigator.baseline retry --at 02:06
python -m support_investigator.baseline retry --at 02:10
python -m support_investigator.baseline missing --at 02:10
```

Run the module with `--help` to list the development scenarios. Each decision includes its evidence references. To inspect the single-call model baseline’s request for the same records, run:

```sh
python -m support_investigator.single_call retry --at 02:06 --model gpt-4.1-mini --show-request
```

With an OpenAI API key configured in the environment as `OPENAI_API_KEY`, omit `--show-request` to run one paid call. The result includes the decision, model and token usage. Citation validation checks that references exist. Whether they support the recommendation still requires grading.

## Development

Application code lives in `support_investigator/`, regression tests in `tests/`, and the design in `docs/`. Run `python -m support_investigator.grading` to grade 13 decision points across 12 synthetic tickets. The grader checks the expected action, required and visible citations, deadline, and one known unsupported diagnosis. Human review is still needed for the meaning of free-text claims. The grading keys stay separate from model inputs. The LangGraph agent can be replayed alongside the rules and fixed-input model.

- [Development casebook](docs/support-investigation-casebook.md)
- [Implementation plan](docs/support-investigator-implementation-plan.md)

## Exercise the PostgreSQL evidence path

From the repository root, use a local disposable database:

```sh
docker compose up -d --wait postgres
python -m venv .venv
.venv/bin/python -m pip install -r requirements-helpdesk.txt
export TRIAGE_TEST_DSN=postgresql://postgres:localdev@127.0.0.1:15432/postgres
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m support_investigator.export_demo delayed-retry
```

The demo generates a CSV and sends it to a controlled destination backed by PostgreSQL. It prints scoped evidence decisions at two simulated times and the committed events. Choose `success`, `rejected`, or `timeout` for the other outcomes. Each run uses an isolated demo account. Integration tests use temporary schemas. Without the DSN, unittest skips the database tests.

## Reproduce the single-call comparison

On 12 synthetic tickets (13 decision points), rules passed 10/13 and the local 0.5B model passed 0/13 automated checks. Seven model outputs gave a deadline for an action other than waiting, two exhausted the output limit, one cited unknown evidence, and the other three chose the wrong action. These counts apply to this model, prompt, output contract and development set.

The [development run](evaluations/development-baselines.jsonl) records one local inference and one rules decision per cutoff, using the same frozen evidence. Start llama.cpp server build b6766 with Qwen2.5-0.5B-Instruct Q4_K_M and run the comparison in another terminal:

```sh
llama-server -m qwen2.5-0.5b-instruct-q4_k_m.gguf -a qwen2.5-0.5b-instruct --port 18080 -t 3 -c 2048 -ngl 0
python -m support_investigator.compare > comparison.jsonl
```

Model file SHA-256: `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`. The runner fixes the seed, temperature and output schema and retains failed decisions. Each row includes an input digest, retrieval time and evidence count, inference latency, token usage, raw model answer and grading errors. The same local data read supplies both methods. Local CPU inference incurs no provider token fee; host compute cost is unmeasured.

- [Model weights](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF)
- [llama.cpp build](https://github.com/ggml-org/llama.cpp/releases/tag/b6766)

## Run the bounded LangGraph agent

```sh
python -m pip install -r requirements-helpdesk.txt
python -m unittest discover -s tests -v
```

The graph runs scoped lookups and decision validation, with a handoff on failure. It allows four read-only lookups with a 4 KiB serialized evidence budget and a 90-second deadline per decision. In the current dispatch path, the graph reads the account’s job index first. The model chooses subsequent reads and submits an action with evidence references. A wait requires a cited active retry. The application derives its deadline and renders the private-note draft. A PostgreSQL-backed worker can checkpoint a validated wait and resume it on a delivery notification or deadline. [Current benchmark and runnable protocol](docs/quality-improvement.md)

To reproduce the earlier two-ticket development comparison with the original decision contract, run:

```sh
llama-server -m qwen2.5-1.5b-instruct-q4_k_m.gguf -a qwen2.5-1.5b-instruct --jinja --port 18081 -t 3 -c 4096 -ngl 0
python -m support_investigator.compare --port 18081 --model qwen2.5-1.5b-instruct --scenario schedule --scenario retry --at 02:06 --with-agent
```

In the [two-ticket development run](evaluations/development-agent-comparison.jsonl), the model chose schedule history on the missing-job ticket and also looked up a receipt and delivery attempts on the retry ticket. Rules passed both checks. The agent and fixed-bundle model passed neither. The agent overlooked the schedule change in its final recommendation and proposed waiting without a deadline on the retry case. The graph rejected the proposed wait and produced a handoff. The run used llama.cpp b6766 and model file SHA-256 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`.

The comparison logs the model's calls, returned evidence, decision, stop reason, latency and evaluation errors. A handoff caused by a guard is counted as a failed agent decision in this comparison. Use the scripted unit tests to reproduce both branches without running a model.

- [Model weights](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF)

## Verify durable waiting

After installing `requirements-helpdesk.txt` and setting `TRIAGE_TEST_DSN` as above, run:

```sh
.venv/bin/python -m unittest discover -s tests -p test_waiting.py -v
```

The test kills the worker process after it commits a retry wait. A fresh process can use the same case and LangGraph checkpoint to verify a receipt at the deadline. A subsequent notification leaves the case at one terminal revision. Other tests cover the opposite trigger order, competing workers, account scope, a missing outcome, and rollback between a graph transition and its revision.

The waiting worker accepts case-specific event and deadline callbacks. It serializes callbacks with a PostgreSQL case-row lock and commits synchronous checkpoint writes and decision revisions together. It uses a fresh receipt or attempt record to resolve a wait without another model call. The tests use a scripted intake model and a controlled clock. The helpdesk dispatcher now drives those callbacks from the export outbox and due deadlines.

## Run the Zendesk workflow

The sandbox setup uses a signed ticket-created webhook, the dispatch worker, and a separate private-note publisher. The local integration suite runs through PostgreSQL and a simulated Zendesk HTTP endpoint. [Sandbox setup and recovery](docs/zendesk-sandbox.md)
