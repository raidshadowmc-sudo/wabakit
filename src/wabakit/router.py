"""Declarative bot router for inbound WhatsApp messages and delivery statuses."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from wabakit.client import WhatsAppCloudClient
from wabakit.models import IncomingMessage, ListSection, ReplyButton, StatusUpdate
from wabakit.store import IdempotentEventStore

MessageHandler = Callable[["WebhookContext", IncomingMessage], Awaitable[None]]
StatusHandler = Callable[[StatusUpdate], Awaitable[None]]


@dataclass
class WebhookContext:
    """Ergonomic reply helper passed to message handlers."""

    client: WhatsAppCloudClient
    message: IncomingMessage
    store: IdempotentEventStore

    async def mark_read(self, *, typing_indicator: bool = False) -> dict[str, Any]:
        return await self.client.mark_as_read(
            self.message.message_id, typing_indicator=typing_indicator
        )

    async def reply_text(self, body: str, *, quote: bool = False) -> dict[str, Any]:
        return await self.client.send_text(
            self.message.from_wa_id,
            body,
            reply_to=self.message.message_id if quote else None,
        )

    async def reply_buttons(
        self,
        body_text: str,
        buttons: list[ReplyButton],
        *,
        header_text: str | None = None,
        footer_text: str | None = None,
    ) -> dict[str, Any]:
        return await self.client.send_reply_buttons(
            self.message.from_wa_id,
            body_text,
            buttons,
            header_text=header_text,
            footer_text=footer_text,
        )

    async def reply_list(
        self,
        body_text: str,
        button_label: str,
        sections: list[ListSection],
        *,
        header_text: str | None = None,
        footer_text: str | None = None,
    ) -> dict[str, Any]:
        return await self.client.send_interactive_list(
            self.message.from_wa_id,
            body_text,
            button_label,
            sections,
            header_text=header_text,
            footer_text=footer_text,
        )


class BotRouter:
    """Routes inbound WhatsApp text, button replies, list selections, and Flows payloads."""

    def __init__(self) -> None:
        self._text_routes: list[tuple[re.Pattern[str], MessageHandler]] = []
        self._button_routes: dict[str, MessageHandler] = {}
        self._list_routes: dict[str, MessageHandler] = {}
        self._flow_routes: list[MessageHandler] = []
        self._fallback: MessageHandler | None = None
        self._status_handlers: list[StatusHandler] = []

    def on_text(self, pattern: str) -> Callable[[MessageHandler], MessageHandler]:
        compiled = re.compile(pattern, re.IGNORECASE)

        def decorator(fn: MessageHandler) -> MessageHandler:
            self._text_routes.append((compiled, fn))
            return fn

        return decorator

    def on_button(self, button_id: str) -> Callable[[MessageHandler], MessageHandler]:
        def decorator(fn: MessageHandler) -> MessageHandler:
            self._button_routes[button_id] = fn
            return fn

        return decorator

    def on_list_row(self, row_id: str) -> Callable[[MessageHandler], MessageHandler]:
        def decorator(fn: MessageHandler) -> MessageHandler:
            self._list_routes[row_id] = fn
            return fn

        return decorator

    def on_flow_submit(self, fn: MessageHandler) -> MessageHandler:
        self._flow_routes.append(fn)
        return fn

    def fallback(self, fn: MessageHandler) -> MessageHandler:
        self._fallback = fn
        return fn

    def on_status(self, fn: StatusHandler) -> StatusHandler:
        self._status_handlers.append(fn)
        return fn

    async def dispatch_message(self, ctx: WebhookContext, msg: IncomingMessage) -> bool:
        if msg.button_id and msg.button_id in self._button_routes:
            await self._button_routes[msg.button_id](ctx, msg)
            return True

        if msg.list_row_id and msg.list_row_id in self._list_routes:
            await self._list_routes[msg.list_row_id](ctx, msg)
            return True

        if msg.flow_response_json is not None and self._flow_routes:
            for fn in self._flow_routes:
                await fn(ctx, msg)
            return True

        if msg.text:
            for compiled, fn in self._text_routes:
                if compiled.search(msg.text):
                    await fn(ctx, msg)
                    return True

        if self._fallback is not None:
            await self._fallback(ctx, msg)
            return True

        return False

    async def dispatch_status(self, status: StatusUpdate) -> None:
        for fn in self._status_handlers:
            await fn(status)
