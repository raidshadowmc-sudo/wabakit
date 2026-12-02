"""Signed Meta WhatsApp webhook payload simulator for local end-to-end testing."""

from __future__ import annotations

import json
import time
import urllib.request
import uuid
from typing import Any

from wabakit.security import compute_hub_signature


def build_text_webhook(
    *,
    from_wa_id: str = "15551234567",
    sender_name: str = "Alex",
    text: str = "Hi",
    waba_id: str = "109876543210987",
    phone_number_id: str = "102938475610293",
    message_id: str | None = None,
    timestamp: int | None = None,
) -> dict[str, Any]:
    """Generate a realistic Meta `whatsapp_business_account` inbound text webhook payload."""
    ts = int(timestamp if timestamp is not None else time.time())
    mid = message_id or f"wamid.{uuid.uuid4().hex[:18]}"
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": waba_id,
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550001111",
                                "phone_number_id": phone_number_id,
                            },
                            "contacts": [
                                {"profile": {"name": sender_name}, "wa_id": from_wa_id}
                            ],
                            "messages": [
                                {
                                    "from": from_wa_id,
                                    "id": mid,
                                    "timestamp": str(ts),
                                    "text": {"body": text},
                                    "type": "text",
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def build_button_reply_webhook(
    *,
    button_id: str,
    button_title: str,
    from_wa_id: str = "15551234567",
    waba_id: str = "109876543210987",
    phone_number_id: str = "102938475610293",
    message_id: str | None = None,
) -> dict[str, Any]:
    """Generate an interactive `button_reply` webhook payload."""
    mid = message_id or f"wamid.{uuid.uuid4().hex[:18]}"
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": waba_id,
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550001111",
                                "phone_number_id": phone_number_id,
                            },
                            "messages": [
                                {
                                    "from": from_wa_id,
                                    "id": mid,
                                    "timestamp": str(int(time.time())),
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "button_reply",
                                        "button_reply": {"id": button_id, "title": button_title},
                                    },
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def build_status_webhook(
    *,
    message_id: str,
    recipient_id: str = "15551234567",
    status: str = "delivered",
    waba_id: str = "109876543210987",
    phone_number_id: str = "102938475610293",
    error_code: int | None = None,
) -> dict[str, Any]:
    """Generate a Meta outbound status webhook (`sent`, `delivered`, `read`, `failed`)."""
    st_obj: dict[str, Any] = {
        "id": message_id,
        "status": status,
        "timestamp": str(int(time.time())),
        "recipient_id": recipient_id,
    }
    if error_code is not None:
        st_obj["errors"] = [{"code": error_code, "title": f"Graph error {error_code}"}]
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": waba_id,
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550001111",
                                "phone_number_id": phone_number_id,
                            },
                            "statuses": [st_obj],
                        },
                    }
                ],
            }
        ],
    }


def dispatch_signed_webhook(
    url: str,
    payload: dict[str, Any],
    *,
    app_secret: str,
    timeout_s: float = 10.0,
) -> tuple[int, str]:
    """Sign `payload` with Meta HMAC-SHA256 and POST to a webhook endpoint."""
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = compute_hub_signature(raw, app_secret)
    req = urllib.request.Request(
        url,
        data=raw,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": sig,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return int(resp.status), resp.read().decode("utf-8")
