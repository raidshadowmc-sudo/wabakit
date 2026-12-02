# wabakit

**Async Meta Business Platform & WhatsApp Business Cloud API SDK, FastAPI Webhook Server, WhatsApp Flows Cryptography, Template Manager, and Webhook Simulator.**

`wabakit` packages the infrastructure every production WhatsApp Business Cloud API integration needs: Meta Graph API v21+ async transport with rate-limit backoff, strict `X-Hub-Signature-256` verification, idempotent SQLite webhook deduplication, 24-hour customer care window enforcement, RSA-OAEP + AES-128-GCM WhatsApp Flows endpoint encryption, and a built-in signed webhook simulator for local testing without waiting on live Meta traffic.

---

## Architecture

```mermaid
flowchart LR
    M[Meta Business Platform / Cloud API] -->|Signed POST /webhook| F[FastAPI Receiver]
    F -->|HMAC-SHA256 Check| S[IdempotentEventStore]
    S -->|Dedupe + 24h Window| R[BotRouter]
    R --> C[WhatsAppCloudClient]
    M2[WhatsApp Flows Client] -->|POST /flows RSA+AES-GCM| F
    CLI[wabakit simulate] -->|Synthetic Signed Webhooks| F
```

## Implemented Capabilities

- **WhatsApp Cloud API Async Client (`WhatsAppCloudClient`)**:
  - Text (`preview_url`, quoted replies), **Interactive Reply Buttons** (validates max 3 buttons / 20-char titles), **Interactive List Messages** (validates max 10 total rows), **CTA URL Buttons**, **Meta Template Messages**, **Read Receipts + Typing Indicators**, and 2-step **Media Upload/Download**.
  - **24-Hour Customer Service Window Guard**: records inbound user activity per `wa_id` and blocks accidental out-of-window free-form messages (`OutsideCustomerWindowError`), prompting template usage before hitting Graph API `131047`.
  - **Meta Graph Error Taxonomy & Backoff**: exponential backoff + jitter on `429`, `5xx`, and Meta throttling codes (`130429`, `131056`, `80007`), plus actionable remediation hints on Graph codes (`190`, `131026`, `131031`, `131047`).
- **Meta Business Platform Asset Client (`MetaBusinessClient`)**:
  - Retrieve WABA profiles (`GET /{waba_id}`), list phone numbers and quality ratings (`GET /{waba_id}/phone_numbers`), subscribe apps to webhooks (`POST /{waba_id}/subscribed_apps`), and inspect/create/delete message templates.
- **FastAPI Webhook Receiver & Idempotent Store**:
  - `GET /webhook` challenge handshake (`hub.mode=subscribe` + constant-time `hub.verify_token` verification).
  - `POST /webhook` raw-byte `X-Hub-Signature-256` HMAC-SHA256 verification and SQLite `INSERT OR IGNORE` deduplication against Meta retries.
  - Declarative `BotRouter` (`@router.on_text`, `@router.on_button`, `@router.on_list_row`, `@router.on_flow_submit`, `@router.on_status`).
- **WhatsApp Flows v5/v6 Cryptography**:
  - RSA-OAEP (`SHA-256`) session key unwrapping + AES-128-GCM request decryption and bitwise-inverted-IV response encryption (`POST /flows` including Meta `ping` healthchecks).
- **Local Meta Webhook Simulator CLI (`wabakit simulate`)**:
  - Builds valid `whatsapp_business_account` text, interactive button, and delivery status envelopes, signs them with `X-Hub-Signature-256`, and dispatches them to your running server.

---

## Installation

```bash
pip install -e .
```

Copy `.env.example` to `.env` and fill in your Meta App & WABA credentials (`META_APP_SECRET`, `META_VERIFY_TOKEN`, `META_ACCESS_TOKEN`, `META_WABA_ID`, `META_PHONE_NUMBER_ID`).

## CLI Quickstart

```bash
# Check environment readiness and configured Meta secrets
wabakit doctor

# Start the local FastAPI webhook server
wabakit serve --host 127.0.0.1 --port 8080

# Simulate a Meta-signed inbound WhatsApp message locally
wabakit simulate --app-secret my_secret --text "hi"

# Simulate an interactive button click webhook
wabakit simulate --app-secret my_secret --button-id order_status --button-title "Order Status"
```

## Python Quickstart

```python
from wabakit import BotRouter, IncomingMessage, MetaSettings, ReplyButton, WebhookContext, create_webhook_app

router = BotRouter()

@router.on_text(r"hello")
async def on_hello(ctx: WebhookContext, msg: IncomingMessage) -> None:
    await ctx.mark_read(typing_indicator=True)
    await ctx.reply_buttons(
        f"Hello {msg.sender_name or 'there'}!",
        buttons=[ReplyButton(id="status", title="Check Order")],
    )

app = create_webhook_app(settings=MetaSettings.from_env(), router=router)
```

See [examples/support_bot.py](examples/support_bot.py) for a full interactive bot example.

## Running Tests

```bash
pip install -e ".[dev]"
pytest -v
```

## License

MIT
