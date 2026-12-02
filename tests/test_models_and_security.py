"""Tests for WhatsApp message constraints, webhook parsing, HMAC signatures, and Flows crypto."""

import base64
import json
import os

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from wabakit.models import (
    InteractiveButtonsMessage,
    InteractiveListMessage,
    ListRow,
    ListSection,
    ReplyButton,
    WebhookPayload,
)
from wabakit.security import (
    compute_hub_signature,
    decrypt_flow_request,
    encrypt_flow_response,
    verify_hub_signature,
    verify_webhook_challenge,
)
from wabakit.simulator import build_button_reply_webhook, build_text_webhook


def test_meta_interactive_validation_limits() -> None:
    with pytest.raises(ValueError):
        InteractiveButtonsMessage(
            body_text="Pick one",
            buttons=[
                ReplyButton(id="1", title="One"),
                ReplyButton(id="2", title="Two"),
                ReplyButton(id="3", title="Three"),
                ReplyButton(id="4", title="Four"),
            ],
        )

    rows = [ListRow(id=f"r{i}", title=f"Item {i}") for i in range(6)]
    with pytest.raises(ValueError):
        InteractiveListMessage(
            body_text="Menu",
            button_label="Open",
            sections=[
                ListSection(title="Section A", rows=rows),
                ListSection(title="Section B", rows=rows),  # 12 rows > 10 cap
            ],
        )


def test_webhook_extraction_text_and_button() -> None:
    text_env = WebhookPayload.model_validate(build_text_webhook(text="Check #441", from_wa_id="995599000111"))
    msgs, statuses = text_env.extract_events()
    assert len(msgs) == 1 and len(statuses) == 0
    assert msgs[0].from_wa_id == "995599000111"
    assert msgs[0].text == "Check #441"

    btn_env = WebhookPayload.model_validate(
        build_button_reply_webhook(button_id="confirm_slot", button_title="Confirm Slot")
    )
    b_msgs, _ = btn_env.extract_events()
    assert b_msgs[0].button_id == "confirm_slot"


def test_hub_signature_and_challenge() -> None:
    secret = "meta_super_secret"
    body = b'{"object":"whatsapp_business_account","entry":[]}'
    sig = compute_hub_signature(body, secret)
    assert verify_hub_signature(body, sig, secret) is True
    assert verify_hub_signature(body + b" ", sig, secret) is False
    assert verify_hub_signature(body, "sha256=deadbeef", secret) is False

    challenge = verify_webhook_challenge(
        mode="subscribe",
        token="verify_123",
        challenge="998877",
        expected_token="verify_123",
    )
    assert challenge == "998877"
    with pytest.raises(PermissionError):
        verify_webhook_challenge(
            mode="subscribe", token="wrong", challenge="1", expected_token="verify_123"
        )


def test_whatsapp_flows_rsa_aes_gcm_roundtrip() -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_key = private_key.public_key()

    aes_key = os.urandom(16)
    iv = os.urandom(16)
    request_json = {"action": "data_exchange", "screen": "BOOKING", "data": {"slot": "14:00"}}
    enc_data = AESGCM(aes_key).encrypt(iv, json.dumps(request_json).encode("utf-8"), None)
    enc_key = pub_key.encrypt(
        aes_key,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )

    body = {
        "encrypted_aes_key": base64.b64encode(enc_key).decode("ascii"),
        "encrypted_flow_data": base64.b64encode(enc_data).decode("ascii"),
        "initial_vector": base64.b64encode(iv).decode("ascii"),
    }
    decrypted = decrypt_flow_request(body, priv_pem)
    assert decrypted.data == request_json

    resp_b64 = encrypt_flow_response(
        {"screen": "CONFIRMED", "data": {"ok": True}},
        aes_key=decrypted.aes_key,
        initial_vector=decrypted.initial_vector,
    )
    inverted_iv = bytes(b ^ 0xFF for b in iv)
    plain_resp = AESGCM(aes_key).decrypt(inverted_iv, base64.b64decode(resp_b64), None)
    assert json.loads(plain_resp.decode("utf-8")) == {"screen": "CONFIRMED", "data": {"ok": True}}
