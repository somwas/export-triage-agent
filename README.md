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
