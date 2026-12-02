"""Example interactive WhatsApp Cloud API support & booking bot using wabakit."""

import uvicorn

from wabakit import (
    BotRouter,
    IncomingMessage,
    ListRow,
    ListSection,
    MetaSettings,
    ReplyButton,
    WebhookContext,
    create_webhook_app,
)

router = BotRouter()


@router.on_text(r"^(hi|hello|menu|start)")
async def show_menu(ctx: WebhookContext, msg: IncomingMessage) -> None:
    await ctx.mark_read(typing_indicator=True)
    await ctx.reply_buttons(
        f"Hi {msg.sender_name or 'there'}! How can we help today?",
        buttons=[
            ReplyButton(id="check_plans", title="View Plans"),
            ReplyButton(id="book_call", title="Book Call"),
            ReplyButton(id="talk_support", title="Human Support"),
        ],
        header_text="Customer Desk",
        footer_text="Powered by wabakit",
    )


@router.on_button("check_plans")
async def send_plans_list(ctx: WebhookContext, msg: IncomingMessage) -> None:
    del msg
    await ctx.reply_list(
        "Select a service tier to inspect turnaround and pricing:",
        button_label="Choose Tier",
        sections=[
            ListSection(
                title="Automation Tiers",
                rows=[
                    ListRow(id="tier_starter", title="Starter ($55)", description="3-day MVP workflow"),
                    ListRow(id="tier_pro", title="Standard ($160)", description="Webhooks + SQLite/Postgres"),
                ],
            )
        ],
    )


@router.on_list_row("tier_starter")
async def handle_starter(ctx: WebhookContext, msg: IncomingMessage) -> None:
    del msg
    await ctx.reply_text("Starter includes webhook routing, HMAC signature checks, and interactive buttons.")


@router.fallback
async def handle_fallback(ctx: WebhookContext, msg: IncomingMessage) -> None:
    del msg
    await ctx.reply_text("Reply with 'menu' to open interactive options.")


if __name__ == "__main__":
    app = create_webhook_app(settings=MetaSettings.from_env(), router=router)
    uvicorn.run(app, host="127.0.0.1", port=8080)
