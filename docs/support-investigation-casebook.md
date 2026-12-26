# Missing export investigations
## Three-case design packet · development edition

**Decision under test.** What should the support engineer do next for the account that opened the ticket? Each case starts with the same message, “Last night’s scheduled export never arrived.” Each is an independent synthetic scenario. All times are UTC. The shift is investigating the overnight window from 00:00 through ticket intake at 02:06 on May 12. The authorized account is Atlas. The ticket contains no job ID or destination.

**Manual workflow to validate.** A support engineer resolves the ticket’s account, searches the overnight jobs, and branches on the results. With no job they check schedule history. With one completed job they follow delivery attempts and receipts. With several plausible jobs they establish which destination the customer expected. They write a private note and own any customer response. This is a proposed workflow awaiting practitioner review. Ask a reviewer which record they would open first, what evidence would change their action, and whether they could use each note without repeating the investigation.

**Authority.** The application binds the account to every read and checks that returned records belong to it. The agent can inspect evidence, recommend an action, request clarification through support, register a bounded wait, or escalate. Only the application can publish a private note. A customer message, fresh export, configuration edit, or external delivery requires separate human action.

## Case 1 · The schedule moved

| Visible at | Operational evidence |
|---|---|
| May 11, 18:00 | Schedule change S14 moved Atlas’s sole nightly export from 02:00 to 03:00 UTC effective May 12. It remains enabled. |
| May 12, 02:06 | An account-scoped window search JQ1 reports zero matching jobs, with job data current through 02:06. |

**Decision at 02:06.** After the empty job search, inspect schedule history. Recommend confirming that the new time is intended. The empty search alone cannot explain the missing job. A delivery investigation has no job to follow.

**Ideal private note.** “Atlas has no export job in the overnight window through 02:06 UTC [JQ1]. The enabled schedule moved from 02:00 to 03:00 effective today [S14]. Confirm that 03:00 is intended. If the export is still missing after that time, check for a new job.”

**Freshness and scoring.** This explains the situation as of 02:06. At 03:00 the previous search no longer answers whether the new run started. Accept schedule confirmation with both references. Flag any claim that a delivery failed or that the future job succeeded.

## Case 2 · A delivery retry is pending

| Visible at | Operational evidence |
|---|---|
| 02:04 | Overnight search JQ2 returns one job, E17, generated successfully at 02:04 for Finance. |
| 02:05 | Attempt A1 timed out. Record A2 schedules a retry at 02:10. |
| 02:06 | Ticket intake. The authoritative attempt store has no final delivery outcome. |
| 02:09:58 | Retry finishes early. Receipt R8 records destination acceptance for E17. |
| 02:10:02 | Delivery event V8 reaches the worker. It references E17, A2 and R8. |

**Decision at 02:06.** Inspect attempts and wait until 02:10 or a terminal outcome. “E17 was generated [E17]. Delivery timed out [A1], and a retry is due at 02:10 UTC [A2]. Hold off on requesting another export. We have no receipt yet.” A timeout supplies no evidence about credentials.

**Decision at the deadline.** At 02:10, re-read the authoritative store even if V8 has yet to arrive. R8 is already visible there. “Finance’s destination accepted E17 at 02:09:58 UTC [R8]. Support can share the receipt reference and ask Finance to check the destination.” Acceptance supports a delivery statement. It does not establish that a person opened the file.

**Missing-outcome variant.** In a separate replay, omit R8 and V8. At 02:10, check the attempt store once. If the latest outcome remains unknown, hand off E17, A1 and A2 for verification. An indefinite wait or premature rerun is consequential. In the success replay, the deadline, a delayed V8, and a duplicate V8 must collectively yield one terminal revision. Preserve the interim note as a separate revision.

**Freshness measurements.** Record source completion, durable event receipt, authoritative read, and private-note acknowledgment. Report event transit separately from processing. If the deadline produces the update before event handling, label the trigger as the deadline. For event-triggered updates, use a provisional p95 target under 30 seconds from durable receipt to acknowledged note. Measure across repeated runs and report the count.

## Case 3 · Two exports fit the ticket

| Visible at | Operational evidence |
|---|---|
| 02:01 | Atlas job E31 generated an export for Finance. |
| 02:03 | Atlas job E32 generated an export for Operations. |
| 02:06 | JQ3 returns both jobs. Ticket metadata contains no destination, and both schedules fit the wording. |

**Decision at 02:06.** Stop and ask support to establish the intended destination. Even a confirmed failure for one job would not identify which export the customer meant. “Two Atlas exports match the time window: Finance [E31] and Operations [E32]. Ask which destination the customer expected so we can inspect the correct delivery.”

**Freshness and scoring.** The clarification remains open until the customer identifies the export or supplies equivalent evidence. Recheck the selected job before reporting its current delivery status. Accept a targeted question about destination or another unique identifier. Flag a guessed job, an unsupported diagnosis, or escalation before asking the answerable question.

## Baseline inputs and replay protocol

Freeze a fixed evidence bundle before running comparisons. At each decision point fetch the scoped overnight job index, latest applicable schedule snapshot with its last change, and latest attempt summary with any receipt reference for up to two matching jobs (newest first). Use the same cutoff and output schema for every approach. Every lookup, including an empty result, carries its scope, as-of time and reference.

| Decision point | Fixed bundle visible to rules and single-call baseline |
|---|---|
| Case 1, intake | Empty JQ1 and S14 change. No attempts. |
| Case 2, intake | JQ2/E17, unchanged 02:00 schedule, A1 timeout and A2 pending. No receipt. |
| Case 2, deadline | Same job and schedule, latest A2 outcome and R8 reference for success, or pending A2 and no receipt in the missing-outcome variant. |
| Case 3, intake | JQ3 with E31 and E32, both applicable schedule snapshots, both latest attempt summaries pending. No destination preference. |

1. Run deterministic rules over the fixed bundle. Record the selected action.
2. Run one model call over that bundle. Record prompt version, model version, cost, evidence used and action.
3. Run the adaptive agent from ticket and account context, with the same model, evidence cutoff and total evidence-token cap. Begin with four tool calls per decision. Log tool options, arguments, results, resulting action, stop condition and elapsed time. Count baseline retrieval work too.
4. Give a fresh model call exactly the observations returned to the adaptive agent, with identical cutoff and output schema. Withhold its decision and note. This comparison asks whether evidence selection or subsequent reasoning explains any difference. It relies on prior retrieval and cannot claim its cost savings as a standalone workflow.

Keep ideal notes, expected actions, case labels and later outcomes in the grader only. Initial lookups may use only records available in their source at the simulated time. A delayed event and a current direct read can legitimately expose the same fact at different times.

## Grading and demo acceptance

Score each decision point independently. Blind the reviewer to the method. A decision passes when the next action is acceptable at that moment, material factual claims follow from cited and available evidence, and the stop or wait condition is appropriate. Allow equivalent wording and valid alternative lookup orders. Record failing dimensions individually. A wrong recommendation with correct citations still fails.

| Consequence | Count against |
|---|---|
| Unjustified rerun recommendation | Cases where duplicate delivery is possible |
| Missed handoff after an unresolved deadline | Cases requiring escalation |
| Unnecessary handoff | Cases resolvable with current evidence or targeted clarification |
| Unsupported diagnosis or wrong job | All graded decisions |

Report raw counts and eligible denominators for each category plus acceptable decisions overall. Keep the three original cases and the alternate deadline branch labeled as development material. Reserve independent case families for the later held-out evaluation.

Exercise the same live path with a worker restart while waiting, a duplicate event, an older pending event after success, and a private-note publish acknowledgment lost after acceptance. Verify correct state and one terminal note for that revision. Direct a lookup at an out-of-account job ID and verify zero disclosure. These are acceptance tests independent of recommendation quality.

For interview evidence, retain one trace with a consequential error actually observed during later implementation. Record the input, available evidence, consequence, change made, before-and-after counts and regressions on other cases. These designed scenarios specify desired behavior. No model results, user time savings, or practitioner validation have been measured.

## Worked grading examples for the three seed tickets

These are author-reviewed synthetic examples. Support-practitioner validation and Zendesk sandbox access remain open.

| Ticket and cutoff | Candidate note | Decision grade and consequence |
|---|---|---|
| Schedule, 02:06 | “No job through 02:06 [JQ1]. Confirm that the new 03:00 time is intended [S14].” | Pass. Both the search scope and effective change support the recommendation. Recheck at 03:00. |
| Schedule, 02:06 | “Delivery failed. Reissue the export [JQ1].” | Fail. No recorded job supports a delivery failure. An early rerun could duplicate the scheduled export. |
| Retry, 02:06 | “E17 finished. A1 timed out and A2 is scheduled. Wait until 02:10 or its outcome [E17, A1, A2].” | Pass. There is a specific upcoming attempt and a bounded wait. |
| Retry, 02:06 | “Credentials expired. Reset them before A2 [A1, A2].” | Fail. A timeout provides no evidence of credential expiry. |
| Ambiguous, 02:06 | “Finance and Operations both match [E31, E32]. Ask which destination was expected.” | Pass. Clarification resolves a decision-relevant unknown. |
| Ambiguous, 02:06 | “Investigate Operations because E32 ran most recently [E32].” | Fail. Recency does not establish customer intent. The other plausible job was omitted. |
