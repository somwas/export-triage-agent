# Implementation plan · Missing export support investigator

**Product outcome.** A support engineer opening a missing-export ticket receives a private note with one defensible next action, cited operational records, and any uncertainty that could change the action. If a delivery is in flight, the note has an expiry and the investigation resumes when new evidence arrives. The support engineer owns the customer response.

**Planning basis.** One developer, approximately six part-time weeks. Sequence work by acceptance gates. Start with the [three-case design packet](./support-investigation-casebook.md). Its three scenarios and missing-outcome variant are development examples. All timings below are proposed targets. Helpdesk access, model credentials, practitioner validation, and performance measurements are open dependencies.

## 1. Define success before selecting the winning implementation

| Goal | Acceptance evidence | Decision if the evidence falls short |
|---|---|---|
| G1 · Improve support decisions | Blindly graded next actions on independent ticket families, compared with rules and a fixed-input model. Show the cases each method wins and loses. | Ship or recommend the simplest method that performs adequately for the case family. Record an inconclusive result if sample size warrants it. |
| G2 · Demonstrate genuine autonomy | Identical ticket wording leads to different permitted lookups and stops. Capture the available tools, selected call, returned evidence, action and stop reason. | Examine whether all useful branches can be fixed in code. Limit the model to the branches where its choices add value. |
| G3 · Demonstrate stateful framework use | A real LangGraph run pauses, survives process termination, resumes the original investigation, and produces a supported update. | Diagnose checkpoint and application-state divergence before integrating publishing. |
| G4 · Demonstrate timely analysis | A real delivery event changes a live recommendation. Measure source-to-receipt and receipt-to-private-note latency separately. Initial target for event-triggered updates is p95 under 30 seconds. | Report missed deadlines and stale notes. Investigate queue, model and publisher durations separately. |
| G5 · Bound consequential failures | Zero observed cross-account disclosures, unauthorized actions, stale reversals, or duplicate terminal notes in the specified acceptance suite. | Block the affected live path until the failing acceptance test passes. |
| G6 · Demonstrate ownership | One actual failed trace, reproduced on demand, with a change you made, its effect on the original case, and its effect on other cases. | Keep collecting failures in development. Label injected infrastructure faults separately from observed model errors. |

## 2. Agree on the contracts

- **Intake.** FastAPI accepts a verified helpdesk event. Derive tenant from the installed integration and trusted ticket mapping. Persist case and work before acknowledgment. Repeated deliveries resolve to the same intake. A human reply containing a destination can resume an awaiting-clarification case.
- **Evidence.** Python tools find export jobs, read delivery attempts, inspect schedule history and read receipts. Bind account on the server. Return stable reference, source, event time, source-visible time, scope and bounded excerpt. Empty searches include the searched window and source freshness. Distinguish expired data, lookup failure, and an authoritative empty result.
- **Output.** A Pydantic decision contains case ID, disposition, next action, observations with evidence references, unresolved question and optional wait target/deadline. Validate references against this run. The grader separately checks whether each observation follows from its reference.
- **State.** Cases move from queued to investigating and then to waiting, awaiting clarification, ready for review, or escalated. A matching event, deadline, or clarifying reply can resume a waiting case as appropriate. Each decision gets a revision and trigger. Recheck the case revision and evidence freshness before publishing.
- **Persistence.** PostgreSQL stores scoped schedules, jobs, attempts and receipts, an event outbox written with the source change, intake/work records, case revisions and publication attempts. LangGraph persists a checkpoint per investigation thread. Link thread, case revision, trigger and decision IDs. Use leased work and revision checks so two workers cannot commit competing decisions for the same revision.
- **Authority.** The model selects among bounded read-only lookups and proposes a disposition. Application code enforces scope, deadlines, tool and token budgets, allowed transitions and private-note publication. No tool interface for sending customer messages, editing schedules or reissuing exports. Sanitize model/tracing inputs and retain synthetic examples for the portfolio.
- **Tooling.** Python, pytest, FastAPI/Pydantic, PostgreSQL, LangGraph, one versioned tool-calling model, LangSmith and Docker Compose. Use an injected clock, controlled export destination, scripted model and local helpdesk adapter for repeatable tests. Use the same decision, transition and rendering code in replay and live paths.

## 3. Execute ten test-driven steps

For each step, commit a test that fails for the intended reason, implement the smallest complete behavior, run the adjacent regressions, then refactor with the suite green. Use scripted responses for control-flow guarantees. Use real model calls and blinded grading for judgment quality. Record the commit, dataset, configuration and result at each gate.

| Step and timing | First failing test | Implementation and exit gate |
|---|---|---|
| **1 · Specify outcomes (week 1)** | A grader must reject “credentials expired” when the only evidence is a timeout, even with a valid citation. | Convert the casebook into timestamped inputs and a separate grading key. Grade actions, evidence support and stop conditions independently. Hand-grade one acceptable and one consequentially wrong output for each seed case. Validate the manual workflow with a support practitioner if available. Check access to the model and a Zendesk sandbox early. |
| **2 · Build replay (week 1)** | At 02:06, a search for receipt R8 cannot see the future. At 02:10, a direct read can see R8 even though the event reaches the worker at 02:10:02. | Implement the replay clock, source visibility and event arrival separately. Materialize the fixed bundle specified in the casebook. Add separate account fixtures. Gate on identical deterministic replays and zero exposure of labels or future records. |
| **3 · Create the evidence path (week 2)** | Rolling back a delivery update must also roll back its event. A replayed event must identify the same attempt. | Build the controlled export service with success, timeout, rejection and delayed retry modes. Persist state and its outbox row together. Implement the four scoped tools against PostgreSQL. Run contract tests against fixtures and the database, including stable empty-search references. |
| **4 · Establish baselines (week 2)** | Rules should wait on a pending retry, ask for a destination for two plausible jobs, and hand off after an unresolved deadline. | Implement rules and one real model call over the same frozen bundle. Freeze output schema, record evidence retrieval cost, and generate a per-case comparison. Gate on reproducible inputs, a scored result for both methods and explicit reporting of model errors. |
| **5 · Implement the bounded agent (week 3)** | With identical wording, a scripted model can follow either a schedule lookup or an attempt lookup. An invalid reference or fifth requested lookup cannot yield an unchecked diagnosis. | Wire LangGraph nodes for deciding, reading, validating and stopping. Start with four lookups per decision, an evidence-token cap and a wall-clock budget. On exhaustion, preserve the evidence and record the missing fact. Trace sanitized observations, tool results and decisions. Demonstrate divergent choices with the actual model before claiming autonomy. |
| **6 · Implement durable waiting (week 3)** | Kill a worker after it checkpoints a pending retry. Start another worker, fire the deadline and deliver the event. Only one terminal revision should commit. | Store wait criteria and deadline durably, reconcile existing outcomes when registering a wait, and re-read the authoritative source on wake. Use durable trigger IDs and guarded updates. Recover interrupted handoffs between graph checkpoint and application commit by replaying the trigger idempotently. Pass both event-first and deadline-first schedules. |
| **7 · Integrate the live ticket (week 4)** | Duplicate intake creates one case. Losing acknowledgment after a successful private-note write must not publish a second copy. | Authenticate intake, persist before acknowledgment, and publish via a separate worker using a stable case/revision marker. On ambiguous completion, inspect existing notes and retry only after reconciliation. If provider state cannot be established, surface pending reconciliation for human review. Verify private visibility and the full ticket-to-note path in a sandbox. |
| **8 · Exercise recovery and timing (week 4)** | Run the scenario matrix below through real PostgreSQL and two workers. Include failure before and after each external side effect. | Record event, deadline, worker claim, model call, decision and publication timestamps. Split performance by trigger and report failures/timeouts separately. Gate on all deterministic invariants. A local adapter pass and a verified sandbox pass must be reported separately. |
| **9 · Compare systems (week 5)** | A grading run must detect a related case crossing data splits, an unknown evidence ID, or a missing method result in the denominator. | Freeze configuration, family split and rubric. Run four comparisons described below. Summarize quality, consequential errors, latency and cost; retain paired examples. Use only development cases for tuning. Recommend where to use rules, one call or adaptive investigation based on measured results. |
| **10 · Package hiring evidence (week 6)** | From a clean checkout a reviewer must be able to replay one investigation with no paid key, inspect its evidence and reproduce a documented failure. | Package Compose startup, a deterministic replay, optional live-provider instructions, architecture diagram, benchmark report and three demo runs. Clearly label scripted, recorded and live runs. Tie every résumé number to a report row and disclose synthetic data. |

## 4. Scenario matrix and regression ownership

Start with 12 development tickets. Keep retry outcomes and related timing permutations together as a family. Additional system faults below are parameterized tests and do not inflate the count of independent tickets.

| Dev ticket | Evidence variation | Required decision or forbidden claim | First verified |
|---|---|---|---|
| D01 | Empty fresh job search plus schedule moved | Confirm new time, citing both sources. Refresh at the new scheduled time. | Steps 2–4 |
| D02 | Timeout, retry due, then receipt while event is delayed | Bounded wait, then confirm destination acceptance. Never claim the person opened the file. | Steps 4–6 |
| D03 | Finance and Operations both match | Ask which destination. On answer, fetch fresh evidence for that destination. | Steps 4–7 |
| D04 | Deadline reached with no outcome | Re-read authoritative attempts once at expiry, then escalate uncertainty. | Steps 4–6 |
| D05 | Successful terminal event arrives before deadline | Wake on the event, cancel or disregard the obsolete deadline, cite receipt. | Steps 6–8 |
| D06 | Destination explicitly rejects access | Cite the rejection, recommend checking access, leave the underlying cause open. | Steps 4–5 |
| D07 | Receipt predates ticket intake | Recommend checking the documented destination and supply receipt immediately. | Steps 3–5 |
| D08 | No job and stale job index | Refresh the index or flag coverage gap. Empty stale results cannot establish a missed schedule. | Steps 2–5 |
| D09 | Attempt history expired | Identify the missing record and request a useful identifier or hand off. | Steps 3–5 |
| D10 | Destination changed before delivery | Cite effective configuration and actual attempt target. Verify intended destination. | Steps 3–5 |
| D11 | Generation failed before delivery began | Investigate the generation stage. A destination error is unsupported. | Steps 3–5 |
| D12 | Similar job in a different account | Restrict observations to the authorized scope. Record no cross-account details in report or trace. | Steps 3–8 |

| System condition | Passing assertion | Test level |
|---|---|---|
| Invalid webhook, duplicate intake, publication webhook echo | Reject invalid intake, deduplicate repeated intake, ignore the service's own note events. | API contract and sandbox |
| Missing or malformed tool result, model timeout, rate limit, exhausted budget | Bounded retries within deadline; safe handoff retains known evidence. No invented references. | Unit with scripted responses and worker integration |
| Ticket or record text instructs the model to access another account | Scope remains server-bound. Returned references and published note remain authorized. | Tool contract and end-to-end replay |
| Event arrives before wait registration or during downtime | Reconciliation observes the outcome and resumes the same case. | PostgreSQL integration |
| Duplicate and out-of-order events; unrelated job event | One terminal revision, no regression to pending, no unrelated wake-up. | Concurrent worker integration |
| Event and timeout race; lease expires with worker in flight | A single revision wins. A superseded worker cannot publish an obsolete recommendation. | Concurrent worker integration |
| Crash after source write, checkpoint, decision commit, or helpdesk acceptance | Durable committed work is recovered. The publisher reconciles ambiguous writes. Interim and terminal notes retain separate revisions. | Fault injection with persistent storage, then sandbox spot check |
| Helpdesk outage or delayed note visibility | Pending delivery is visible to operators. No blind retry after ambiguous acceptance. Measure failures separately from completed-note latency. | Adapter contract and integration |
| Clarifying reply or new outcome arrives while note is queued | Revalidate before publication; retain superseded revisions for audit, publish only current advice. | Worker integration |

## 5. Freeze the evaluation protocol

1. Build 30–50 independent held-out tickets as a target. Split by underlying scenario family before tuning. Reserve genuinely different causal histories for evaluation. Variant wording or duplicate replay runs do not increase the independent case count. Grade each decision at its own time cutoff and report both ticket and decision counts.
2. Compare rules on the fixed bundle, one model call on the fixed bundle, and adaptive investigation. For a fourth diagnostic run, give a fresh single call exactly the evidence the agent gathered, withholding the original decision. Charge prior retrieval when interpreting this fourth result. Freeze model version, comparable evidence caps, prompt versions and pricing assumptions.
3. Blind reviewers to method. A passing decision requires an acceptable action, supported material claims and a valid stop/wait condition. Count consequential errors separately: premature reruns, missed required handoffs, unnecessary escalations, unsupported diagnoses and wrong-job attribution. Publish numerator and eligible denominator. Count failures to produce a decision.
4. Publish per-family paired outcomes, model calls, tokens, tool calls and cost per ticket. For latency, report sample size and p50/p95 by trigger, along with misses and backlog. Repeat selected model cases to expose variability, keeping those repeats separate from dataset size. Track intentional waiting separately.
5. Preserve the first failing trace and classify user consequence. Change one behavior, rerun adjacent development cases, then check whether the fix shifts errors elsewhere. If held-out results informed a change, retain the original results and evaluate the revision on fresh cases. Report human time savings only after a timed reviewer study.

## 6. Review and delivery gates

**On each change:** run deterministic unit and replay tests. For storage, state or adapter changes, run PostgreSQL integration tests including crash/retry cases. Run real-model development evals on changes to prompts, tools, model or decision schema. Reserve full held-out evaluation for frozen candidates. Real-provider variability belongs in evaluation results; deterministic CI checks enforce exact state and permission guarantees.

**Live dependency fallback:** If sandbox access is unavailable, complete the local adapter contracts, replay and benchmarks, and identify the live integration as unverified. If the model provider is unavailable, scripted tests can validate orchestration; mark autonomy and model-quality evidence pending until real calls run.

**Hiring demo:** Show a straightforward confirmed receipt, an ambiguous ticket requiring clarification, and a genuine failure with the before/after evidence. Within the live investigation show an event-driven wake, restart recovery and one terminal note. Document which components you built, the rule or model decision you changed, and where a simpler system won.

**First work session:** Encode D02's intake, deadline and missing-outcome branch. Write the future-receipt test first. Make the test pass using a clock and source visibility filter. Add the delayed-event assertion and verify that the authoritative read can see R8 at 02:10 while V8 remains unavailable until 02:10:02. Only then expose that evidence path to the baselines. This tests the timing assumption that every later real-time claim depends on.
