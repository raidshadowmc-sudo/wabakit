"""End-to-end FastAPI webhook server, idempotency dedupe, and Flows tests."""

import asyncio
import base64
import json
import os
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from wabakit.client import WhatsAppCloudClient
from wabakit.config import MetaSettings
from wabakit.models import IncomingMessage, StatusUpdate
from wabakit.router import BotRouter, WebhookContext
from wabakit.security import compute_hub_signature
from wabakit.server import create_webhook_app
from wabakit.simulator import (
    build_button_reply_webhook,
    build_status_webhook,
    build_text_webhook,
)
from wabakit.store import IdempotentEventStore


async def _asgi_request(
    app: Any,
    *,
    method: str,
    path: str,
    query_string: bytes = b"",
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> tuple[int, bytes]:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string,
        "headers": raw_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8080),
    }
    sent_chunks: list[dict[str, Any]] = []
    body_consumed = False

    async def receive() -> dict[str, Any]:
        nonlocal body_consumed
        if not body_consumed:
            body_consumed = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent_chunks.append(message)

    await app(scope, receive, send)
    status = next(m["status"] for m in sent_chunks if m["type"] == "http.response.start")
    resp_body = b"".join(m.get("body", b"") for m in sent_chunks if m["type"] == "http.response.body")
    return int(status), resp_body


def test_webhook_server_idempotency_routing_and_flows(tmp_path) -> None:
    async def _run() -> None:
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")

        secret = "webhook_secret_42"
        store = IdempotentEventStore(tmp_path / "srv.db")
        await store.initialize()

        settings = MetaSettings(
            app_secret=secret,
            verify_token="meta_verify_ok",
            access_token="dummy",
            phone_number_id="555001",
            flow_private_key_pem=priv_pem,
            db_path=str(tmp_path / "srv.db"),
        )

        handled: list[str] = []
        statuses_seen: list[str] = []

        class _RecordingClient(WhatsAppCloudClient):
            async def send_text(self, to: str, body: str, **kwargs: Any) -> dict[str, Any]:
                del kwargs
                handled.append(f"reply:{to}:{body}")
                return {"messages": [{"id": "wamid.mock"}]}

        router = BotRouter()

        @router.on_text(r"pricing")
        async def handle_pricing(ctx: WebhookContext, msg: IncomingMessage) -> None:
            handled.append(f"text:{msg.message_id}")
            await ctx.reply_text("Starter plan is $40.")

        @router.on_button("book_demo")
        async def handle_btn(ctx: WebhookContext, msg: IncomingMessage) -> None:
            del ctx
            handled.append(f"button:{msg.button_id}")

        @router.on_status
        async def handle_status(st: StatusUpdate) -> None:
            statuses_seen.append(f"{st.message_id}:{st.status}")

        app = create_webhook_app(
            settings=settings,
            router=router,
            client=_RecordingClient(settings, store=store),
            store=store,
            inline_dispatch=True,
        )

        # 1. GET /webhook verification challenge
        st_code, challenge_body = await _asgi_request(
            app,
            method="GET",
            path="/webhook",
            query_string=b"hub.mode=subscribe&hub.verify_token=meta_verify_ok&hub.challenge=CHAL99",
        )
        assert st_code == 200 and challenge_body == b"CHAL99"

        # 2. Invalid signature rejected with 401
        txt_bytes = json.dumps(build_text_webhook(text="pricing", message_id="wamid.dup.1")).encode("utf-8")
        st_bad, _ = await _asgi_request(
            app,
            method="POST",
            path="/webhook",
            headers={"X-Hub-Signature-256": "sha256=bad", "Content-Type": "application/json"},
            body=txt_bytes,
        )
        assert st_bad == 401

        # 3. Valid POST delivered twice -> handled ONCE (idempotent!)
        good_sig = compute_hub_signature(txt_bytes, secret)
        for expected_msgs in (1, 0):
            code, resp = await _asgi_request(
                app,
                method="POST",
                path="/webhook",
                headers={"X-Hub-Signature-256": good_sig, "Content-Type": "application/json"},
                body=txt_bytes,
            )
            assert code == 200
            assert json.loads(resp)["messages"] == expected_msgs

        assert handled == ["text:wamid.dup.1", "reply:15551234567:Starter plan is $40."]
        assert await store.is_window_open("15551234567") is True

        # 4. Button reply + Delivery status
        btn_bytes = json.dumps(
            build_button_reply_webhook(button_id="book_demo", button_title="Book Demo")
        ).encode("utf-8")
        await _asgi_request(
            app,
            method="POST",
            path="/webhook",
            headers={
                "X-Hub-Signature-256": compute_hub_signature(btn_bytes, secret),
                "Content-Type": "application/json",
            },
            body=btn_bytes,
        )
        assert "button:book_demo" in handled

        st_bytes = json.dumps(build_status_webhook(message_id="wamid.out.9", status="read")).encode("utf-8")
        await _asgi_request(
            app,
            method="POST",
            path="/webhook",
            headers={
                "X-Hub-Signature-256": compute_hub_signature(st_bytes, secret),
                "Content-Type": "application/json",
            },
            body=st_bytes,
        )
        assert statuses_seen == ["wamid.out.9:read"]
        saved_st = await store.get_delivery_status("wamid.out.9")
        assert saved_st is not None and saved_st["status"] == "read"

        # 5. Encrypted WhatsApp Flows `ping` endpoint check
        aes_key = os.urandom(16)
        iv = os.urandom(16)
        enc_ping = AESGCM(aes_key).encrypt(iv, b'{"action":"ping"}', None)
        enc_key = private_key.public_key().encrypt(
            aes_key,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None,
            ),
        )
        flow_req = json.dumps(
            {
                "encrypted_aes_key": base64.b64encode(enc_key).decode("ascii"),
                "encrypted_flow_data": base64.b64encode(enc_ping).decode("ascii"),
                "initial_vector": base64.b64encode(iv).decode("ascii"),
            }
        ).encode("utf-8")
        f_code, f_resp = await _asgi_request(
            app,
            method="POST",
            path="/flows",
            headers={"Content-Type": "application/json"},
            body=flow_req,
        )
        assert f_code == 200
        plain_flow = AESGCM(aes_key).decrypt(
            bytes(b ^ 0xFF for b in iv), base64.b64decode(f_resp), None
        )
        assert json.loads(plain_flow) == {"data": {"status": "active"}}

    asyncio.run(_run())
