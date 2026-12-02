"""Strict Pydantic v2 models for WhatsApp Business Cloud API and Meta Business Platform."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class TextMessage(BaseModel):
    """Outbound free-form WhatsApp text payload."""

    body: str = Field(min_length=1, max_length=4096)
    preview_url: bool = False

    def to_api_payload(self, to: str, *, reply_to: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "text",
            "text": {"preview_url": self.preview_url, "body": self.body},
        }
        if reply_to:
            payload["context"] = {"message_id": reply_to}
        return payload


class ReplyButton(BaseModel):
    """WhatsApp interactive reply button (max 3 buttons, title <= 20 chars)."""

    id: str = Field(min_length=1, max_length=256)
    title: str = Field(min_length=1, max_length=20)


class InteractiveButtonsMessage(BaseModel):
    """Interactive reply-button message enforcing Meta's 3-button and length caps."""

    body_text: str = Field(min_length=1, max_length=1024)
    buttons: list[ReplyButton] = Field(min_length=1, max_length=3)
    header_text: str | None = Field(default=None, max_length=60)
    footer_text: str | None = Field(default=None, max_length=60)

    def to_api_payload(self, to: str) -> dict[str, Any]:
        interactive: dict[str, Any] = {
            "type": "button",
            "body": {"text": self.body_text},
            "action": {
                "buttons": [
                    {"type": "reply", "reply": {"id": b.id, "title": b.title}}
                    for b in self.buttons
                ]
            },
        }
        if self.header_text:
            interactive["header"] = {"type": "text", "text": self.header_text}
        if self.footer_text:
            interactive["footer"] = {"text": self.footer_text}
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": interactive,
        }


class ListRow(BaseModel):
    """Selectable row in an interactive WhatsApp List Message."""

    id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=24)
    description: str | None = Field(default=None, max_length=72)


class ListSection(BaseModel):
    """Section grouping rows in an interactive WhatsApp List Message."""

    title: str = Field(min_length=1, max_length=24)
    rows: list[ListRow] = Field(min_length=1, max_length=10)


class InteractiveListMessage(BaseModel):
    """Interactive list message enforcing Meta's max 10 total rows constraint."""

    body_text: str = Field(min_length=1, max_length=4096)
    button_label: str = Field(min_length=1, max_length=20)
    sections: list[ListSection] = Field(min_length=1, max_length=10)
    header_text: str | None = Field(default=None, max_length=60)
    footer_text: str | None = Field(default=None, max_length=60)

    @model_validator(mode="after")
    def _validate_total_rows(self) -> "InteractiveListMessage":
        total_rows = sum(len(section.rows) for section in self.sections)
        if total_rows > 10:
            raise ValueError(f"WhatsApp interactive lists support at most 10 rows total (got {total_rows}).")
        return self

    def to_api_payload(self, to: str) -> dict[str, Any]:
        interactive: dict[str, Any] = {
            "type": "list",
            "body": {"text": self.body_text},
            "action": {
                "button": self.button_label,
                "sections": [
                    {
                        "title": sec.title,
                        "rows": [
                            {
                                "id": row.id,
                                "title": row.title,
                                **({"description": row.description} if row.description else {}),
                            }
                            for row in sec.rows
                        ],
                    }
                    for sec in self.sections
                ],
            },
        }
        if self.header_text:
            interactive["header"] = {"type": "text", "text": self.header_text}
        if self.footer_text:
            interactive["footer"] = {"text": self.footer_text}
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": interactive,
        }


class CTAUrlMessage(BaseModel):
    """Interactive Call-to-Action external URL button message."""

    body_text: str = Field(min_length=1, max_length=1024)
    display_text: str = Field(min_length=1, max_length=20)
    url: str = Field(min_length=8)
    header_text: str | None = Field(default=None, max_length=60)
    footer_text: str | None = Field(default=None, max_length=60)

    @field_validator("url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        if not v.startswith(("https://", "http://")):
            raise ValueError("CTA URL must start with http:// or https://")
        return v

    def to_api_payload(self, to: str) -> dict[str, Any]:
        interactive: dict[str, Any] = {
            "type": "cta_url",
            "body": {"text": self.body_text},
            "action": {
                "name": "cta_url",
                "parameters": {"display_text": self.display_text, "url": self.url},
            },
        }
        if self.header_text:
            interactive["header"] = {"type": "text", "text": self.header_text}
        if self.footer_text:
            interactive["footer"] = {"text": self.footer_text}
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": interactive,
        }


class TemplateParameter(BaseModel):
    """Parameter value injected into a pre-approved Meta message template."""

    type: Literal["text", "currency", "date_time", "image", "document", "video"] = "text"
    text: str | None = None
    payload: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        if self.type == "text":
            return {"type": "text", "text": self.text or ""}
        return {"type": self.type, **(self.payload or {})}


class TemplateComponent(BaseModel):
    """Component block (`header`, `body`, `button`) for a Meta TemplateMessage."""

    type: Literal["header", "body", "button"]
    sub_type: Literal["quick_reply", "url"] | None = None
    index: str | None = None
    parameters: list[TemplateParameter] = Field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "type": self.type,
            "parameters": [p.to_dict() for p in self.parameters],
        }
        if self.sub_type is not None:
            out["sub_type"] = self.sub_type
        if self.index is not None:
            out["index"] = self.index
        return out


class TemplateMessage(BaseModel):
    """Meta-approved business-initiated template message (allowed outside 24h window)."""

    name: str = Field(min_length=1, max_length=512)
    language_code: str = Field(default="en_US")
    components: list[TemplateComponent] = Field(default_factory=list)

    def to_api_payload(self, to: str) -> dict[str, Any]:
        template_obj: dict[str, Any] = {
            "name": self.name,
            "language": {"code": self.language_code},
        }
        if self.components:
            template_obj["components"] = [c.to_dict() for c in self.components]
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "template",
            "template": template_obj,
        }


class WABAProfile(BaseModel):
    """Meta WhatsApp Business Account resource returned by Graph API."""

    id: str
    name: str = ""
    currency: str = ""
    timezone_id: str = ""
    message_template_namespace: str = ""


class PhoneNumberAsset(BaseModel):
    """Business phone number registered under a WABA."""

    id: str
    display_phone_number: str = ""
    verified_name: str = ""
    quality_rating: str = "UNKNOWN"
    code_verification_status: str = ""
    throughput: dict[str, Any] = Field(default_factory=dict)


class MessageTemplateAsset(BaseModel):
    """Template metadata from Meta Business Platform (`/<waba_id>/message_templates`)."""

    id: str
    name: str
    language: str
    category: str
    status: str
    components: list[dict[str, Any]] = Field(default_factory=list)


class IncomingMessage(BaseModel):
    """Normalized inbound WhatsApp message extracted from a Graph Webhook payload."""

    message_id: str
    from_wa_id: str
    sender_name: str = ""
    phone_number_id: str
    waba_id: str
    timestamp: int
    message_type: str
    text: str = ""
    button_id: str | None = None
    list_row_id: str | None = None
    flow_response_json: dict[str, Any] | None = None
    media_id: str | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class StatusUpdate(BaseModel):
    """Normalized outbound message delivery status (`sent`, `delivered`, `read`, `failed`)."""

    message_id: str
    recipient_id: str
    status: str
    timestamp: int
    phone_number_id: str
    waba_id: str
    errors: list[dict[str, Any]] = Field(default_factory=list)


class WebhookPayload(BaseModel):
    """Top-level Meta `whatsapp_business_account` webhook envelope parser."""

    object: str
    entry: list[dict[str, Any]] = Field(default_factory=list)

    def extract_events(self) -> tuple[list[IncomingMessage], list[StatusUpdate]]:
        """Flatten Meta nested `entry -> changes -> value` into typed messages & statuses."""
        messages: list[IncomingMessage] = []
        statuses: list[StatusUpdate] = []
        if self.object != "whatsapp_business_account":
            return messages, statuses

        for entry_item in self.entry:
            waba_id = str(entry_item.get("id", ""))
            for change in entry_item.get("changes", []):
                if change.get("field") != "messages":
                    continue
                value = change.get("value") or {}
                metadata = value.get("metadata") or {}
                phone_number_id = str(metadata.get("phone_number_id", ""))

                contacts_map: dict[str, str] = {}
                for c in value.get("contacts", []):
                    wa_id = str(c.get("wa_id", ""))
                    name = str((c.get("profile") or {}).get("name", ""))
                    if wa_id:
                        contacts_map[wa_id] = name

                for msg in value.get("messages", []):
                    msg_type = str(msg.get("type", "unknown"))
                    wa_id = str(msg.get("from", ""))
                    text = ""
                    button_id = None
                    list_row_id = None
                    flow_data = None
                    media_id = None

                    if msg_type == "text":
                        text = str((msg.get("text") or {}).get("body", ""))
                    elif msg_type == "button":
                        btn = msg.get("button") or {}
                        text = str(btn.get("text", ""))
                        button_id = str(btn.get("payload", text))
                    elif msg_type == "interactive":
                        inter = msg.get("interactive") or {}
                        inter_type = inter.get("type")
                        if inter_type == "button_reply":
                            br = inter.get("button_reply") or {}
                            button_id = br.get("id")
                            text = str(br.get("title", ""))
                        elif inter_type == "list_reply":
                            lr = inter.get("list_reply") or {}
                            list_row_id = lr.get("id")
                            text = str(lr.get("title", ""))
                        elif inter_type == "nfm_reply":
                            nfm = inter.get("nfm_reply") or {}
                            raw_json = nfm.get("response_json")
                            if isinstance(raw_json, str):
                                import json

                                flow_data = json.loads(raw_json)
                            elif isinstance(raw_json, dict):
                                flow_data = raw_json
                    elif msg_type in {"image", "document", "audio", "video", "sticker"}:
                        media_obj = msg.get(msg_type) or {}
                        media_id = media_obj.get("id")
                        text = str(media_obj.get("caption", ""))

                    messages.append(
                        IncomingMessage(
                            message_id=str(msg.get("id", "")),
                            from_wa_id=wa_id,
                            sender_name=contacts_map.get(wa_id, ""),
                            phone_number_id=phone_number_id,
                            waba_id=waba_id,
                            timestamp=int(msg.get("timestamp", 0)),
                            message_type=msg_type,
                            text=text,
                            button_id=button_id,
                            list_row_id=list_row_id,
                            flow_response_json=flow_data,
                            media_id=media_id,
                            raw=msg,
                        )
                    )

                for st in value.get("statuses", []):
                    statuses.append(
                        StatusUpdate(
                            message_id=str(st.get("id", "")),
                            recipient_id=str(st.get("recipient_id", "")),
                            status=str(st.get("status", "")),
                            timestamp=int(st.get("timestamp", 0)),
                            phone_number_id=phone_number_id,
                            waba_id=waba_id,
                            errors=list(st.get("errors", [])),
                        )
                    )

        return messages, statuses
