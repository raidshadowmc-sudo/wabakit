"""Async WhatsApp Cloud API & Meta Business Platform Graph API clients."""

from __future__ import annotations

import asyncio
import random
from pathlib import Path
from typing import Any

import aiohttp

from wabakit.config import MetaSettings
from wabakit.models import (
    CTAUrlMessage,
    InteractiveButtonsMessage,
    InteractiveListMessage,
    ListSection,
    MessageTemplateAsset,
    PhoneNumberAsset,
    ReplyButton,
    TemplateComponent,
    TemplateMessage,
    TextMessage,
    WABAProfile,
)
from wabakit.store import IdempotentEventStore

META_ERROR_HINTS: dict[int, str] = {
    190: "OAuth access token expired or invalid. Rotate System User token in Meta Business Manager.",
    80007: "WABA API call rate limit reached. Back off and retry.",
    130429: "WhatsApp Cloud API throughput limit exceeded. Retry with exponential backoff.",
    131026: "Message undeliverable (recipient not on WhatsApp or outdated client).",
    131031: "WhatsApp Business Account locked due to policy or billing issue.",
    131047: "24-hour customer service window expired. Send an approved TemplateMessage instead.",
    131056: "Pair rate limit hit (too many messages to the same recipient in short succession).",
}

RETRYABLE_GRAPH_CODES = {130429, 131056, 80007}


class OutsideCustomerWindowError(RuntimeError):
    """Raised when sending a free-form message outside the 24h customer care window."""


class MetaAPIError(RuntimeError):
    """Structured Meta Graph API error preserving error codes, fbtrace_id, and remediation hints."""

    def __init__(
        self,
        *,
        http_status: int,
        message: str,
        code: int | None = None,
        error_subcode: int | None = None,
        fbtrace_id: str | None = None,
        raw: dict[str, Any] | None = None,
    ) -> None:
        self.http_status = http_status
        self.code = code
        self.error_subcode = error_subcode
        self.fbtrace_id = fbtrace_id
        self.raw = raw or {}
        self.hint = META_ERROR_HINTS.get(code or -1, "")
        detail = f"[HTTP {http_status} / Graph {code}] {message}"
        if self.hint:
            detail += f" | Hint: {self.hint}"
        super().__init__(detail)


class _GraphBaseClient:
    """Shared async aiohttp transport with Meta Bearer auth and jittered backoff."""

    def __init__(
        self,
        settings: MetaSettings,
        *,
        session: aiohttp.ClientSession | None = None,
        max_retries: int = 3,
        base_backoff_s: float = 0.25,
    ) -> None:
        self.settings = settings
        self._external_session = session
        self._owned_session: aiohttp.ClientSession | None = None
        self.max_retries = max_retries
        self.base_backoff_s = base_backoff_s

    async def __aenter__(self) -> "_GraphBaseClient":
        await self._get_session()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._external_session is not None:
            return self._external_session
        if self._owned_session is None or self._owned_session.closed:
            self._owned_session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=30.0)
            )
        return self._owned_session

    async def close(self) -> None:
        if self._owned_session is not None and not self._owned_session.closed:
            await self._owned_session.close()
            self._owned_session = None

    def _auth_headers(self) -> dict[str, str]:
        token = self.settings.access_token.get_secret_value()
        return {"Authorization": f"Bearer {token}"} if token else {}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        data: Any = None,
        absolute_url: str | None = None,
    ) -> Any:
        url = absolute_url or f"{self.settings.api_root}/{path.lstrip('/')}"
        session = await self._get_session()

        for attempt in range(self.max_retries + 1):
            headers = self._auth_headers()
            async with session.request(
                method,
                url,
                json=json_body,
                params=params,
                data=data,
                headers=headers,
            ) as resp:
                if 200 <= resp.status < 300:
                    ctype = resp.headers.get("Content-Type", "")
                    if "application/json" in ctype or ctype == "":
                        try:
                            return await resp.json()
                        except Exception:
                            return await resp.read()
                    return await resp.read()

                raw_err: dict[str, Any] = {}
                try:
                    raw_err = await resp.json()
                except Exception:
                    raw_err = {"error": {"message": await resp.text()}}

                err_obj = raw_err.get("error", {}) if isinstance(raw_err, dict) else {}
                code = err_obj.get("code")
                subcode = err_obj.get("error_subcode")
                fbtrace = err_obj.get("fbtrace_id")
                msg = str(err_obj.get("message", f"HTTP {resp.status}"))

                retryable = resp.status in {429, 500, 502, 503, 504} or code in RETRYABLE_GRAPH_CODES
                if retryable and attempt < self.max_retries:
                    delay = self.base_backoff_s * (2**attempt) + random.uniform(0.0, 0.1)
                    await asyncio.sleep(delay)
                    continue

                raise MetaAPIError(
                    http_status=resp.status,
                    message=msg,
                    code=code,
                    error_subcode=subcode,
                    fbtrace_id=fbtrace,
                    raw=raw_err,
                )

        raise RuntimeError("Unreachable Graph retry loop exit.")


class WhatsAppCloudClient(_GraphBaseClient):
    """High-level async client for WhatsApp Cloud API messaging, media, and window guards."""

    def __init__(
        self,
        settings: MetaSettings,
        *,
        session: aiohttp.ClientSession | None = None,
        store: IdempotentEventStore | None = None,
        enforce_window: bool = False,
        max_retries: int = 3,
        base_backoff_s: float = 0.25,
    ) -> None:
        super().__init__(
            settings,
            session=session,
            max_retries=max_retries,
            base_backoff_s=base_backoff_s,
        )
        self.store = store
        self.enforce_window = enforce_window

    async def _guard_window(self, to: str) -> None:
        if not self.enforce_window or self.store is None:
            return
        if not await self.store.is_window_open(to):
            raise OutsideCustomerWindowError(
                f"24h customer care window closed for {to}. Use send_template() instead."
            )

    async def _post_message(self, payload: dict[str, Any], *, is_template: bool = False) -> dict[str, Any]:
        if not self.settings.phone_number_id:
            raise ValueError("phone_number_id is required to send WhatsApp messages.")
        if not is_template:
            await self._guard_window(str(payload["to"]))
        return await self._request(
            "POST",
            f"{self.settings.phone_number_id}/messages",
            json_body=payload,
        )

    async def send_text(
        self,
        to: str,
        body: str,
        *,
        preview_url: bool = False,
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        msg = TextMessage(body=body, preview_url=preview_url)
        return await self._post_message(msg.to_api_payload(to, reply_to=reply_to))

    async def send_reply_buttons(
        self,
        to: str,
        body_text: str,
        buttons: list[ReplyButton],
        *,
        header_text: str | None = None,
        footer_text: str | None = None,
    ) -> dict[str, Any]:
        msg = InteractiveButtonsMessage(
            body_text=body_text,
            buttons=buttons,
            header_text=header_text,
            footer_text=footer_text,
        )
        return await self._post_message(msg.to_api_payload(to))

    async def send_interactive_list(
        self,
        to: str,
        body_text: str,
        button_label: str,
        sections: list[ListSection],
        *,
        header_text: str | None = None,
        footer_text: str | None = None,
    ) -> dict[str, Any]:
        msg = InteractiveListMessage(
            body_text=body_text,
            button_label=button_label,
            sections=sections,
            header_text=header_text,
            footer_text=footer_text,
        )
        return await self._post_message(msg.to_api_payload(to))

    async def send_cta_url(
        self,
        to: str,
        body_text: str,
        display_text: str,
        url: str,
        *,
        header_text: str | None = None,
        footer_text: str | None = None,
    ) -> dict[str, Any]:
        msg = CTAUrlMessage(
            body_text=body_text,
            display_text=display_text,
            url=url,
            header_text=header_text,
            footer_text=footer_text,
        )
        return await self._post_message(msg.to_api_payload(to))

    async def send_template(
        self,
        to: str,
        template_name: str,
        *,
        language_code: str = "en_US",
        components: list[TemplateComponent] | None = None,
    ) -> dict[str, Any]:
        msg = TemplateMessage(
            name=template_name,
            language_code=language_code,
            components=components or [],
        )
        return await self._post_message(msg.to_api_payload(to), is_template=True)

    async def mark_as_read(self, message_id: str, *, typing_indicator: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": message_id,
        }
        if typing_indicator:
            payload["typing_indicator"] = {"type": "text"}
        return await self._request(
            "POST",
            f"{self.settings.phone_number_id}/messages",
            json_body=payload,
        )

    async def upload_media(
        self,
        file_path: str | Path,
        *,
        mime_type: str = "application/octet-stream",
    ) -> str:
        """Upload binary media to WhatsApp Cloud API and return the resulting `media_id`."""
        src = Path(file_path)
        form = aiohttp.FormData()
        form.add_field("messaging_product", "whatsapp")
        form.add_field("type", mime_type)
        form.add_field(
            "file",
            src.read_bytes(),
            filename=src.name,
            content_type=mime_type,
        )
        res = await self._request("POST", f"{self.settings.phone_number_id}/media", data=form)
        return str(res["id"])

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        """Fetch signed Meta media URL and download authenticated media bytes."""
        meta = await self._request("GET", f"{media_id}")
        media_url = str(meta["url"])
        mime_type = str(meta.get("mime_type", "application/octet-stream"))
        raw_bytes = await self._request("GET", "", absolute_url=media_url)
        return bytes(raw_bytes), mime_type


class MetaBusinessClient(_GraphBaseClient):
    """Meta Business Platform client for WABA discovery, webhook subscriptions, and templates."""

    def _require_waba(self) -> str:
        if not self.settings.waba_id:
            raise ValueError("waba_id is required for Meta Business Platform operations.")
        return self.settings.waba_id

    async def get_waba(self) -> WABAProfile:
        waba_id = self._require_waba()
        res = await self._request(
            "GET",
            waba_id,
            params={"fields": "id,name,currency,timezone_id,message_template_namespace"},
        )
        return WABAProfile.model_validate(res)

    async def list_phone_numbers(self) -> list[PhoneNumberAsset]:
        waba_id = self._require_waba()
        res = await self._request(
            "GET",
            f"{waba_id}/phone_numbers",
            params={"fields": "id,display_phone_number,verified_name,quality_rating,code_verification_status,throughput"},
        )
        return [PhoneNumberAsset.model_validate(item) for item in res.get("data", [])]

    async def subscribe_app(self) -> dict[str, Any]:
        """Subscribe the configured Meta App to this WABA's webhook events."""
        waba_id = self._require_waba()
        return await self._request("POST", f"{waba_id}/subscribed_apps")

    async def list_templates(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[MessageTemplateAsset]:
        waba_id = self._require_waba()
        params: dict[str, Any] = {"limit": limit}
        if status:
            params["status"] = status
        res = await self._request("GET", f"{waba_id}/message_templates", params=params)
        return [MessageTemplateAsset.model_validate(item) for item in res.get("data", [])]

    async def create_template(
        self,
        *,
        name: str,
        category: str,
        language: str,
        components: list[dict[str, Any]],
    ) -> dict[str, Any]:
        waba_id = self._require_waba()
        return await self._request(
            "POST",
            f"{waba_id}/message_templates",
            json_body={
                "name": name,
                "category": category.upper(),
                "language": language,
                "components": components,
            },
        )

    async def delete_template(self, name: str) -> dict[str, Any]:
        waba_id = self._require_waba()
        return await self._request(
            "DELETE",
            f"{waba_id}/message_templates",
            params={"name": name},
        )
