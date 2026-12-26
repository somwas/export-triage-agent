# Recovery and timing

The local acceptance suite exercises two independent PostgreSQL worker connections racing an event against its deadline. The simulated Zendesk endpoint accepts one internal note and loses the acknowledgment. Reconciliation finds the original private marker. The assertions require one terminal revision and one private note. Other cases cover worker death after checkpointing, source transaction rollback, missing and duplicate events, foreign and unrelated jobs, a rate-limited model, an unresolved helpdesk outage, and a support-confirmed clarification superseding a queued draft.

Run the timing exercise against a disposable database.

```sh
TRIAGE_TEST_DSN="$TRIAGE_DSN" .venv/bin/python -m support_investigator.timing --poll-seconds 1
```

For delivery-triggered cases, the timer starts after the producer commits the outcome. For deadline-triggered cases, it starts when the controlled deadline becomes due. The harness waits one second before dispatch and one second before publication to exercise the local polling cadence. It records decision commit, PUT start, acceptance, and acknowledgment on a monotonic clock. Lost acknowledgments and unresolved outages have separate outcomes and do not enter acknowledged-note percentiles. The local hold before retry and any model call from intake are outside the timer.

Runtime workers emit structured timestamps for observed delivery events and their source timestamp, case claims, model calls, decision writes, and publication attempts, acknowledgments and reconciliations. These logs contain correlation metadata and operational statuses without ticket bodies or model completions. Database transaction outcomes remain the source of truth.

The results below use scripted intake choices and simulated Zendesk HTTP transport. They demonstrate the local pipeline and provide no live Zendesk latency estimate. Sandbox verification still requires authorized sandbox configuration. [Raw timing samples](../evaluations/recovery-timing.json) · [Sandbox setup](zendesk-sandbox.md)

| Trigger | Acknowledged notes | p50 | p95 |
|---|---:|---:|---:|
| Event | 12 | 2.030 s | 2.113 s |
| Deadline | 12 | 2.028 s | 2.077 s |
| Missing | 1 | 2.079 s | 2.079 s |

One accepted note with a lost acknowledgment reconciled to its existing comment. One simulated outage stayed pending review. The local event p95 met the provisional 30-second target for this sample.
