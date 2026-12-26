"""Zendesk signature verification and private-comment API."""

import base64
import hmac
import re
from datetime import datetime, timedelta

import httpx


class HelpdeskError(Exception):
    """The provider could not verify or accept this operation."""


class AmbiguousWrite(HelpdeskError):
    """The provider may already have accepted the note."""


def verify_signature(secret, timestamp, signature, body, now):
    try:
        signed_at = datetime.fromisoformat(timestamp)
        if abs(now - signed_at) > timedelta(minutes=5):
            return False
        expected = base64.b64encode(hmac.digest(secret, timestamp.encode() + body, "sha256"))
        return hmac.compare_digest(expected, signature.encode("ascii"))
    except (TypeError, ValueError):
        return False


class Zendesk:
    def __init__(self, subdomain, email, token, *, transport=None):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", subdomain):
            raise ValueError("Expected a Zendesk subdomain")
        self.client = httpx.Client(base_url=f"https://{subdomain}.zendesk.com/api/v2/",
                                   auth=(email + "/token", token), timeout=5,
                                   follow_redirects=False, transport=transport)

    def close(self):
        self.client.close()

    def _get(self, path, **kwargs):
        try:
            response = self.client.get(path, **kwargs)
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError("Expected a JSON object")
            return result
        except (httpx.HTTPError, ValueError) as exc:
            raise HelpdeskError("Zendesk read failed") from exc

    def _ticket(self, ticket, organization):
        record = self._get(f"tickets/{ticket}.json").get("ticket")
        if not isinstance(record, dict) or record.get("organization_id") != organization:
            raise HelpdeskError("Ticket organization could not be verified")
        return record

    def post_private(self, ticket, organization, body):
        record = self._ticket(ticket, organization)
        stamp = record.get("updated_at")
        if not isinstance(stamp, str) or not stamp:
            raise HelpdeskError("Ticket version could not be verified")
        try:
            response = self.client.put(f"tickets/{ticket}.json", json={"ticket": {
                "comment": {"body": body, "public": False},
                "safe_update": True,
                "updated_stamp": stamp,
            }})
        except httpx.RequestError as exc:
            raise AmbiguousWrite("Zendesk write acknowledgment unavailable") from exc
        if response.status_code in {400, 401, 403, 404, 409, 422, 429}:
            raise HelpdeskError(f"Zendesk rejected the note (HTTP {response.status_code})")
        if response.status_code != 200:
            raise AmbiguousWrite(f"Zendesk write returned HTTP {response.status_code}")
        # Ticket updates do not return the comment ID. The caller can reconcile
        # using the private marker after recording that Zendesk accepted the write.
        return None

    def find_private(self, ticket, organization, marker):
        self._ticket(ticket, organization)
        params = {"page[size]": 100, "sort_order": "desc"}
        for _ in range(10):
            page = self._get(f"tickets/{ticket}/comments.json", params=params)
            for comment in page.get("comments", ()):
                body = comment.get("body") or ""
                if comment.get("public") is False and body.rstrip().endswith("\n" + marker):
                    return comment["id"]
            meta = page.get("meta", {})
            if not meta.get("has_more"):
                return None
            cursor = meta.get("after_cursor")
            if not cursor:
                break
            params["page[after]"] = cursor
        raise HelpdeskError("Could not complete Zendesk comment search")
