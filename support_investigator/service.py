"""FastAPI webhook and separate worker commands for the Zendesk integration."""

import argparse
import os
import time
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from .helpdesk import Dispatcher, Publisher, initialize_helpdesk, persist_clarification, persist_ticket
from .zendesk import Zendesk, verify_signature


class TicketEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    event: str
    ticket_id: int = Field(gt=0, le=2**63 - 1)
    organization_id: int = Field(gt=0, le=2**63 - 1)
    description: str = Field(min_length=1, max_length=4000)
    comment_id: int | None = Field(default=None, gt=0, le=2**63 - 1)


def create_app(connect, secret, organizations, *, now=lambda: datetime.now(timezone.utc)):
    if not secret or not organizations:
        raise ValueError("Signing secret and trusted organization mapping are required")
    app = FastAPI()

    def save(event, account):
        with connect() as db:
            if event.event == "ticket_clarified":
                persist_clarification(db, event.ticket_id, event.organization_id, account,
                                      event.comment_id, event.description)
            else:
                persist_ticket(db, event.ticket_id, event.organization_id, account, event.description)

    @app.post("/webhooks/zendesk", status_code=202, response_class=Response)
    async def receive(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 65_536:
                raise HTTPException(413, "Webhook too large")
        headers = request.headers
        if not verify_signature(secret, headers.get("x-zendesk-webhook-signature-timestamp", ""),
                                headers.get("x-zendesk-webhook-signature", ""), bytes(body), now()):
            raise HTTPException(401, "Invalid webhook signature")
        try:
            event = TicketEvent.model_validate_json(body)
        except ValidationError as exc:
            raise HTTPException(422, "Invalid ticket event") from exc
        if event.event not in {"ticket_created", "ticket_clarified"}:
            return Response(status_code=202)
        if event.event == "ticket_clarified" and event.comment_id is None:
            raise HTTPException(422, "Clarification requires a comment ID")
        account = organizations.get(event.organization_id)
        if account is None:
            raise HTTPException(403, "Unknown Zendesk organization")
        try:
            await run_in_threadpool(save, event, account)
        except ValueError as exc:
            raise HTTPException(409, "Ticket organization conflict") from exc
        return Response(status_code=202)

    return app


def main():
    import logging

    import psycopg

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("init", "api", "dispatch", "publish"))
    args = parser.parse_args()

    def connect():
        return psycopg.connect(os.environ["TRIAGE_DSN"], autocommit=True)

    if args.mode == "api":
        import json

        import uvicorn

        organizations = {int(key): value for key, value in json.loads(os.environ["ZENDESK_ORGANIZATIONS"]).items()}
        app = create_app(connect, os.environ["ZENDESK_WEBHOOK_SECRET"].encode(), organizations)
        uvicorn.run(app, host="127.0.0.1", port=8000)
        return

    with connect() as db:
        if args.mode == "init":
            from .storage import initialize
            from .waiting import initialize_waiting

            initialize(db)
            initialize_waiting(db)
            initialize_helpdesk(db)
        elif args.mode == "dispatch":
            from .local_model import tool_model
            from .waiting import WaitingWorker

            model = tool_model(os.environ["TRIAGE_MODEL"], port=int(os.getenv("TRIAGE_MODEL_PORT", "18080")))
            dispatcher = Dispatcher(WaitingWorker(db, model))
            while True:
                dispatcher.tick()
                time.sleep(1)
        else:
            provider = Zendesk(os.environ["ZENDESK_SUBDOMAIN"], os.environ["ZENDESK_EMAIL"],
                               os.environ["ZENDESK_API_TOKEN"])
            try:
                publisher = Publisher(db, provider)
                while True:
                    publisher.tick()
                    time.sleep(1)
            finally:
                provider.close()


if __name__ == "__main__":
    main()
