"""Command-line interface for wabakit webhook server, signature tools, and Meta simulation."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click
import uvicorn

from wabakit.config import MetaSettings
from wabakit.router import BotRouter, WebhookContext
from wabakit.models import IncomingMessage, ReplyButton
from wabakit.security import compute_hub_signature, verify_hub_signature
from wabakit.server import create_webhook_app
from wabakit.simulator import (
    build_button_reply_webhook,
    build_text_webhook,
    dispatch_signed_webhook,
)


@click.group()
def main() -> None:
    """wabakit: Meta Business Platform & WhatsApp Business Cloud API toolkit."""


@main.command()
def doctor() -> None:
    """Validate installed dependencies and Meta environment configuration."""
    settings = MetaSettings.from_env()
    report = {
        "python": sys.version.split()[0],
        "graph_api_version": settings.graph_api_version,
        "waba_id_configured": bool(settings.waba_id),
        "phone_number_id_configured": bool(settings.phone_number_id),
        "access_token_configured": bool(settings.access_token.get_secret_value()),
        "app_secret_configured": bool(settings.app_secret.get_secret_value()),
        "verify_token_configured": bool(settings.verify_token.get_secret_value()),
    }
    click.echo(json.dumps(report, indent=2))


@main.command("sign-payload")
@click.argument("json_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--app-secret", envvar="META_APP_SECRET", required=True)
def sign_payload(json_file: Path, app_secret: str) -> None:
    """Compute Meta `X-Hub-Signature-256` for a raw webhook JSON file."""
    raw = json_file.read_bytes()
    click.echo(compute_hub_signature(raw, app_secret))


@main.command("verify-sig")
@click.argument("json_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--signature", required=True, help="Header value e.g. sha256=...")
@click.option("--app-secret", envvar="META_APP_SECRET", required=True)
def verify_sig(json_file: Path, signature: str, app_secret: str) -> None:
    """Verify a Meta webhook signature against a saved JSON request body."""
    ok = verify_hub_signature(json_file.read_bytes(), signature, app_secret)
    click.echo(json.dumps({"valid": ok}))
    if not ok:
        raise SystemExit(1)


@main.command()
@click.option("--url", default="http://127.0.0.1:8080/webhook", show_default=True)
@click.option("--app-secret", envvar="META_APP_SECRET", required=True)
@click.option("--text", default="", help="Simulate an inbound WhatsApp text message.")
@click.option("--button-id", default="", help="Simulate an interactive button_reply click.")
@click.option("--button-title", default="Confirm", help="Title for simulated button click.")
@click.option("--wa-id", default="15551234567", show_default=True)
def simulate(
    url: str,
    app_secret: str,
    text: str,
    button_id: str,
    button_title: str,
    wa_id: str,
) -> None:
    """Sign and send a synthetic Meta webhook event to a running server."""
    if button_id:
        payload = build_button_reply_webhook(
            button_id=button_id, button_title=button_title, from_wa_id=wa_id
        )
    else:
        payload = build_text_webhook(text=text or "Hi support", from_wa_id=wa_id)

    status, body = dispatch_signed_webhook(url, payload, app_secret=app_secret)
    click.echo(json.dumps({"http_status": status, "response": json.loads(body)}, indent=2))


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8080, show_default=True, type=int)
def serve(host: str, port: int) -> None:
    """Run a default echo/support WhatsApp webhook server from environment variables."""
    settings = MetaSettings.from_env()
    router = BotRouter()

    @router.on_text(r"^(hi|hello|start)$")
    async def greet(ctx: WebhookContext, msg: IncomingMessage) -> None:
        del msg
        await ctx.mark_read(typing_indicator=True)
        await ctx.reply_buttons(
            "Welcome to Support. Choose an option:",
            buttons=[
                ReplyButton(id="order_status", title="Order Status"),
                ReplyButton(id="talk_human", title="Human Agent"),
            ],
        )

    app = create_webhook_app(settings=settings, router=router)
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
