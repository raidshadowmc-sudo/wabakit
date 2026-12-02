"""FastAPI webhook receiver & encrypted WhatsApp Flows endpoint server."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request, Response

from wabakit.client import WhatsAppCloudClient
from wabakit.config import MetaSettings
from wabakit.models import WebhookPayload
from wabakit.router import BotRouter, WebhookContext
from wabakit.security import (
    decrypt_flow_request,
    encrypt_flow_response,
    verify_hub_signature,
    verify_webhook_challenge,
)
from wabakit.store import IdempotentEventStore

FlowActionHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def create_webhook_app(
    *,
    settings: MetaSettings,
    router: BotRouter | None = None,
    client: WhatsAppCloudClient | None = None,
    store: IdempotentEventStore | None = None,
    flow_handler: FlowActionHandler | None = None,
    inline_dispatch: bool = False,
) -> FastAPI:
    """Create a production-ready FastAPI server for Meta WhatsApp webhooks & Flows."""
    active_store = store or IdempotentEventStore(settings.db_path)
    active_router = router or BotRouter()
    active_client = client or WhatsAppCloudClient(settings, store=active_store)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await active_store.initialize()
        yield
        if client is None:
            await active_client.close()

    app = FastAPI(title="wabakit WhatsApp Cloud Webhook", version="0.1.0", lifespan=lifespan)

    async def _process_webhook_payload(payload: WebhookPayload) -> dict[str, int]:
        messages, statuses = payload.extract_events()
        processed_msgs = 0
        processed_statuses = 0

        for msg in messages:
            if not await active_store.claim_event(f"msg:{msg.message_id}", kind="message"):
                continue
            await active_store.record_inbound_activity(msg.from_wa_id, msg.timestamp)
            ctx = WebhookContext(client=active_client, message=msg, store=active_store)
            await active_router.dispatch_message(ctx, msg)
            processed_msgs += 1

        for st in statuses:
            key = f"status:{st.message_id}:{st.status}:{st.timestamp}"
            if not await active_store.claim_event(key, kind="status"):
                continue
            err_code = st.errors[0].get("code") if st.errors else None
            await active_store.upsert_delivery_status(
                message_id=st.message_id,
                recipient_id=st.recipient_id,
                status=st.status,
                timestamp=st.timestamp,
                error_code=int(err_code) if err_code is not None else None,
            )
            await active_router.dispatch_status(st)
            processed_statuses += 1

        return {"messages": processed_msgs, "statuses": processed_statuses}

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "graph_version": settings.graph_api_version}

    @app.get("/webhook")
    async def webhook_challenge(
        mode: str | None = Query(default=None, alias="hub.mode"),
        token: str | None = Query(default=None, alias="hub.verify_token"),
        challenge: str | None = Query(default=None, alias="hub.challenge"),
    ) -> Response:
        try:
            accepted = verify_webhook_challenge(
                mode=mode,
                token=token,
                challenge=challenge,
                expected_token=settings.verify_token.get_secret_value(),
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return Response(content=accepted, media_type="text/plain")

    @app.post("/webhook")
    async def webhook_receive(
        request: Request,
        background_tasks: BackgroundTasks,
        x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    ) -> dict[str, Any]:
        raw_body = await request.body()
        app_secret = settings.app_secret.get_secret_value()
        if not verify_hub_signature(raw_body, x_hub_signature_256, app_secret):
            raise HTTPException(status_code=401, detail="Invalid X-Hub-Signature-256")

        payload = WebhookPayload.model_validate_json(raw_body)
        if inline_dispatch:
            stats = await _process_webhook_payload(payload)
            return {"received": True, **stats}

        background_tasks.add_task(_process_webhook_payload, payload)
        return {"received": True, "queued": True}

    @app.post("/flows")
    async def flows_endpoint(request: Request) -> Response:
        if settings.flow_private_key_pem is None:
            raise HTTPException(status_code=501, detail="flow_private_key_pem not configured.")
        encrypted_body = await request.json()
        try:
            decrypted = decrypt_flow_request(
                encrypted_body,
                settings.flow_private_key_pem.get_secret_value(),
            )
        except Exception as exc:
            raise HTTPException(status_code=421, detail=f"Flow decryption failed: {exc}") from exc

        action = str(decrypted.data.get("action", "")).lower()
        if action == "ping":
            out_data: dict[str, Any] = {"data": {"status": "active"}}
        elif flow_handler is not None:
            out_data = await flow_handler(decrypted.data)
        else:
            out_data = {"screen": decrypted.data.get("screen", "SUCCESS"), "data": {}}

        cipher_b64 = encrypt_flow_response(
            out_data,
            aes_key=decrypted.aes_key,
            initial_vector=decrypted.initial_vector,
        )
        return Response(content=cipher_b64, media_type="text/plain")

    return app
