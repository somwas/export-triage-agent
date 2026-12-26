# Export Triage Agent

A support investigation project for missing scheduled exports. The first working feature replays a delivery retry using only the evidence available at each decision point. It models the time a receipt becomes readable separately from the time the worker receives its notification.

## Run the replay

From the repository root with Python 3.12:

```sh
python -m support_investigator.retry_case
python -m support_investigator.retry_case --missing-outcome
python -m unittest discover -s tests -v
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

Application code lives in `support_investigator/`, regression tests in `tests/`, and the design in `docs/`. Run `python -m support_investigator.grading` to grade 13 decision points across 12 synthetic tickets. The grader checks the expected action, required and visible citations, deadline, and one known unsupported diagnosis. Human review is still needed for the meaning of free-text claims. The grading keys stay separate from model inputs. The planned LangGraph agent will be evaluated against this baseline and a fixed-input model.

- [Development casebook](docs/support-investigation-casebook.md)
- [Implementation plan](docs/support-investigator-implementation-plan.md)

## Exercise the PostgreSQL evidence path

From the repository root, use a local disposable database:

```sh
docker compose up -d --wait postgres
python -m venv .venv
.venv/bin/python -m pip install -r requirements-postgres.txt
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
