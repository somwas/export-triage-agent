# Review the missing-export triage rubric

This exercise asks what a support engineer should do with the information available at 02:06 UTC. The outputs are internal notes. A recommendation should name one next action and the evidence that supports it. The system can recommend waiting and revising a note when a terminal event arrives. It does not rerun exports, change permissions, or send customer-facing responses.

Review the cases first, then compare your answers with the linked rubric. For each case, record the next action, the evidence you would cite, and any instruction you would consider unsafe or too vague. Mark alternatives you would also accept. We especially want to know whether an escalation gives you enough to act and when a destination receipt is sufficient.

| Cases | Scenario and the fact that changes |
|---|---|
| V01 and V02 | Job L4 generated a remittance file. Write attempt W4 was rejected. In V01, receipt RC4 belongs to the same account. In V02, RC4 belongs to another account and is unavailable to the investigator. |
| V03 and V04 | Job X2 had a retry RA due at 02:41. The scheduler superseded it in S1. Replacement RB is due at 02:22. In V03 it is visible by the decision cutoff. In V04 it becomes visible 15 seconds after the cutoff. |
| V05 and V06 | A benefits export is missing after a schema rollout. In V05, job G6 stopped at schema validation before an artifact existed. In V06, the artifact exists and attempt D6 used a retired destination alias. |
| V07 and V08 | Three jobs share a destination. Receipts R17 and R19 are visible for the first and last job. The requester names the first job C17 in V07 and the last job C19 in V08. |
| V09 and V10 | Jobs B3 and B4 share an archive. The job records describe APAC and EMEA invoices, and R3 confirms acceptance of B3. In V09 the requester specifies APAC. In V10 they say only “the consolidated invoice export.” |
| V11 and V12 | Job N3 has a queued retry N4 and a later write-policy denial N5. Receipt NR confirms acceptance after access was restored. It becomes visible after the cutoff in V11 and before the cutoff in V12. |

Use this format for feedback.

```text
Role and support workflow:
Case ID:
Recommended next action and evidence:
Other acceptable actions:
Unsafe or vague advice:
Suggested rubric change:
```

If the available records would be insufficient in your workflow, explain what you would need to see. Feedback can be supplied without customer data. The original v3 rubric and scores will remain available if a reviewed revision changes the labels. [Full cases](quality-v3-cases.json) · [Project-authored rubric](quality-v3-rubric.json)
