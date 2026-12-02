"""Async integration tests against a mock Meta Graph API aiohttp server."""

import asyncio
from aiohttp import web

from wabakit.client import (
    MetaAPIError,
    MetaBusinessClient,
    OutsideCustomerWindowError,
    WhatsAppCloudClient,
)
from wabakit.config import MetaSettings
from wabakit.models import ReplyButton
from wabakit.store import IdempotentEventStore


def test_cloud_client_retry_window_and_meta_assets(tmp_path) -> None:
    async def _run() -> None:
        calls: list[tuple[str, str]] = []
        attempts = {"messages": 0}

        async def handle_messages(request: web.Request) -> web.Response:
            calls.append((request.method, request.path))
            attempts["messages"] += 1
            if attempts["messages"] == 1:
                return web.json_response(
                    {"error": {"message": "Rate limit", "code": 130429, "fbtrace_id": "tr1"}},
                    status=429,
                )
            body = await request.json()
            if body.get("type") == "text" and body["text"]["body"] == "trigger_131047":
                return web.json_response(
                    {"error": {"message": "Re-engagement expired", "code": 131047}},
                    status=400,
                )
            return web.json_response({"messages": [{"id": "wamid.out.1"}]})

        async def handle_waba(request: web.Request) -> web.Response:
            calls.append((request.method, request.path))
            return web.json_response(
                {"id": "109876", "name": "Asterion Biz", "currency": "USD", "timezone_id": "1"}
            )

        async def handle_phones(request: web.Request) -> web.Response:
            return web.json_response(
                {
                    "data": [
                        {
                            "id": "555001",
                            "display_phone_number": "+1 555-010-9999",
                            "verified_name": "Asterion Support",
                            "quality_rating": "GREEN",
                        }
                    ]
                }
            )

        async def handle_templates(request: web.Request) -> web.Response:
            if request.method == "POST":
                return web.json_response({"id": "tpl_99", "status": "PENDING"})
            return web.json_response(
                {
                    "data": [
                        {
                            "id": "tpl_1",
                            "name": "order_update",
                            "language": "en_US",
                            "category": "UTILITY",
                            "status": "APPROVED",
                            "components": [],
                        }
                    ]
                }
            )

        async def handle_media_meta(request: web.Request) -> web.Response:
            return web.json_response({"url": f"http://{request.host}/download/blob1", "mime_type": "text/plain"})

        async def handle_media_blob(_: web.Request) -> web.Response:
            return web.Response(body=b"invoice-bytes", content_type="text/plain")

        app = web.Application()
        app.router.add_post("/v21.0/555001/messages", handle_messages)
        app.router.add_get("/v21.0/109876", handle_waba)
        app.router.add_get("/v21.0/109876/phone_numbers", handle_phones)
        app.router.add_get("/v21.0/109876/message_templates", handle_templates)
        app.router.add_post("/v21.0/109876/message_templates", handle_templates)
        app.router.add_get("/v21.0/med_77", handle_media_meta)
        app.router.add_get("/download/blob1", handle_media_blob)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]

        try:
            store = IdempotentEventStore(tmp_path / "events.db")
            await store.initialize()

            settings = MetaSettings(
                graph_base_url=f"http://127.0.0.1:{port}",
                access_token="sys_token",
                waba_id="109876",
                phone_number_id="555001",
            )

            async with WhatsAppCloudClient(
                settings, store=store, enforce_window=True, base_backoff_s=0.01
            ) as wa:
                # 24h window closed -> raises before hitting network
                raised = False
                try:
                    await wa.send_text("15551112222", "Hello")
                except OutsideCustomerWindowError:
                    raised = True
                assert raised is True

                # Template is always allowed outside 24h window & recovers after 429 retry
                res_tpl = await wa.send_template("15551112222", "order_update")
                assert res_tpl["messages"][0]["id"] == "wamid.out.1"
                assert attempts["messages"] == 2

                # Open 24h window -> interactive buttons work
                await store.record_inbound_activity("15551112222")
                res_btn = await wa.send_reply_buttons(
                    "15551112222",
                    "Need help?",
                    [ReplyButton(id="yes", title="Yes"), ReplyButton(id="no", title="No")],
                )
                assert res_btn["messages"][0]["id"] == "wamid.out.1"

                # Error taxonomy hint on 131047
                try:
                    await wa.send_text("15551112222", "trigger_131047")
                    assert False, "Expected MetaAPIError"
                except MetaAPIError as exc:
                    assert exc.code == 131047
                    assert "TemplateMessage" in exc.hint

                # 2-step media download
                raw, mime = await wa.download_media("med_77")
                assert raw == b"invoice-bytes" and mime == "text/plain"

            async with MetaBusinessClient(settings) as biz:
                profile = await biz.get_waba()
                assert profile.name == "Asterion Biz"
                phones = await biz.list_phone_numbers()
                assert phones[0].quality_rating == "GREEN"
                tpls = await biz.list_templates()
                assert tpls[0].name == "order_update"
        finally:
            await runner.cleanup()

    asyncio.run(_run())
