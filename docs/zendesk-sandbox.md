# Zendesk sandbox setup

## Start the local services

Use the development database and install the helpdesk requirements from the repository root.

```sh
docker compose up -d --wait postgres
python -m venv .venv
.venv/bin/python -m pip install -r requirements-helpdesk.txt
export TRIAGE_DSN=postgresql://postgres:localdev@127.0.0.1:15432/postgres
.venv/bin/python -m support_investigator.service init
```

Configure these variables in the respective processes. Use sandbox accounts and credentials.

| Process | Configuration |
|---|---|
| API | `TRIAGE_DSN`, the webhook signing secret as `ZENDESK_WEBHOOK_SECRET`, and a JSON map from Zendesk organization IDs to export accounts as `ZENDESK_ORGANIZATIONS`, for example `{"712":"Atlas"}` |
| Dispatch | `TRIAGE_DSN`, the local llama.cpp model alias as `TRIAGE_MODEL`, and optionally `TRIAGE_MODEL_PORT` (default 18080). Start llama.cpp with native tool calling as shown in the README. |
| Publisher | `TRIAGE_DSN`, `ZENDESK_SUBDOMAIN`, `ZENDESK_EMAIL`, and `ZENDESK_API_TOKEN` for a sandbox user who can add internal notes |

Run each mode in its own process.

```sh
.venv/bin/python -m support_investigator.service api
.venv/bin/python -m support_investigator.service dispatch
.venv/bin/python -m support_investigator.service publish
```

Use `dispatch --hybrid` to try rules-first investigation in the sandbox. The dispatcher still needs a configured model because unresolved cases use LangGraph's model-driven lookups. [Development trial](quality-improvement.md#hybrid-development-trial)

## Send one sandbox ticket

1. Route an HTTPS endpoint you control to the API's local port 8000. In Zendesk, configure a signed POST webhook to `/webhooks/zendesk` and a trigger for new missing-export tickets. Scope the trigger to the mapped sandbox organization. Use ticket creation as the trigger condition so the integration's own private notes do not cause intake.
2. Configure the trigger to send a rendered JSON body like the example below. JSON-encode the ticket description and send numeric ticket and organization IDs. Obtain the signing secret from the webhook configuration. The API verifies both Zendesk signature headers and returns HTTP 202 after committing intake.

```json
{
  "event": "ticket_created",
  "ticket_id": 42,
  "organization_id": 712,
  "description": "Last night's scheduled export never arrived."
}
```

3. Seed a controlled export belonging to the mapped account, then open a matching test ticket in Zendesk. Verify the private note from an agent account and check that the requester view omits it. For a wait that the model validates, advance the controlled export with a terminal delivery attempt. The dispatcher polls PostgreSQL for delivery outcomes and deadlines. Confirm that the replacement note cites the delivery record and that repeating intake does not create another case.

The repository currently verifies this workflow through local integration tests. A live Zendesk sandbox run requires the configuration above.

## Check uncertain publication

Each revision has a durable marker. The publisher verifies the ticket's organization and sends a version-checked update with `public: false`. After an ambiguous response or restart, it searches private comments for the marker. An inconclusive lookup stays in reconciliation for operator review and later reads. It never causes an automatic resend. Definite write rejections appear as blocked.

```sql
SELECT account, case_id, revision, status, issue, marker
FROM helpdesk_publications
WHERE status IN ('sending', 'reconcile', 'blocked')
ORDER BY next_check_at;
```

For a repeatable local run using a signed webhook, real PostgreSQL and a simulated Zendesk endpoint:

```sh
TRIAGE_TEST_DSN="$TRIAGE_DSN" .venv/bin/python -m unittest discover -s tests -p test_helpdesk.py -v
```

- [Zendesk webhook signature verification](https://developer.zendesk.com/documentation/webhooks/verifying/)
- [Zendesk tickets API](https://developer.zendesk.com/api-reference/ticketing/tickets/tickets/)

For a clarification, use a separate signed trigger that fires only after an agent confirms the intended export on a case waiting for clarification. Send `event: ticket_clarified`, the same ticket and organization IDs, the numeric `comment_id`, and the confirmed detail as `description`. Duplicate comment IDs are recorded once. An unposted clarification draft is superseded when the case is queued again.
