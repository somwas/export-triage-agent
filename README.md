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

## Development

Application code lives in `support_investigator/`, regression tests in `tests/`, and the design in `docs/`. The next milestone is the deterministic decision baseline. The planned LangGraph agent will be evaluated against this baseline and a fixed-input model.

- [Development casebook](docs/support-investigation-casebook.md)
- [Implementation plan](docs/support-investigator-implementation-plan.md)
