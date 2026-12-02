"""Meta webhook signature verification, hub challenge, and WhatsApp Flows v5/v6 crypto."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class SignatureVerificationError(PermissionError):
    """Raised when `X-Hub-Signature-256` fails HMAC-SHA256 verification."""


def compute_hub_signature(payload: bytes, app_secret: str) -> str:
    """Compute Meta's `X-Hub-Signature-256` header (`sha256=<hex>`)."""
    digest = hmac.new(app_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_hub_signature(payload: bytes, signature_header: str | None, app_secret: str) -> bool:
    """Constant-time validation of Meta's `X-Hub-Signature-256` webhook header."""
    if not app_secret or not signature_header:
        return False
    expected = compute_hub_signature(payload, app_secret)
    return hmac.compare_digest(expected, signature_header.strip())


def verify_webhook_challenge(
    *,
    mode: str | None,
    token: str | None,
    challenge: str | None,
    expected_token: str,
) -> str:
    """Validate Meta Graph webhook GET subscription handshake and return hub.challenge."""
    if mode != "subscribe" or token is None or challenge is None:
        raise PermissionError("Invalid Meta webhook subscription challenge parameters.")
    if not expected_token or not hmac.compare_digest(token, expected_token):
        raise PermissionError("Meta webhook verify_token mismatch.")
    return challenge


@dataclass
class DecryptedFlowPayload:
    """Decrypted WhatsApp Flows request body plus AES session key & IV for response encryption."""

    data: dict[str, Any]
    aes_key: bytes
    initial_vector: bytes


def _invert_iv(iv: bytes) -> bytes:
    """Meta WhatsApp Flows spec: invert every bit of the 16-byte IV for response encryption."""
    return bytes(b ^ 0xFF for b in iv)


def decrypt_flow_request(
    encrypted_body: dict[str, str],
    private_key_pem: bytes | str,
    *,
    passphrase: bytes | None = None,
) -> DecryptedFlowPayload:
    """Decrypt an incoming WhatsApp Flows RSA-OAEP(SHA-256) + AES-128-GCM request."""
    pem_bytes = (
        private_key_pem.encode("utf-8")
        if isinstance(private_key_pem, str)
        else private_key_pem
    )
    private_key = serialization.load_pem_private_key(pem_bytes, password=passphrase)

    encrypted_aes_key = base64.b64decode(encrypted_body["encrypted_aes_key"])
    encrypted_flow_data = base64.b64decode(encrypted_body["encrypted_flow_data"])
    initial_vector = base64.b64decode(encrypted_body["initial_vector"])

    aes_key = private_key.decrypt(  # type: ignore[union-attr]
        encrypted_aes_key,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )

    plaintext = AESGCM(aes_key).decrypt(initial_vector, encrypted_flow_data, None)
    return DecryptedFlowPayload(
        data=json.loads(plaintext.decode("utf-8")),
        aes_key=aes_key,
        initial_vector=initial_vector,
    )


def encrypt_flow_response(
    response_payload: dict[str, Any],
    *,
    aes_key: bytes,
    initial_vector: bytes,
) -> str:
    """Encrypt a WhatsApp Flows JSON response using bitwise-inverted IV and AES-GCM."""
    encoded = json.dumps(response_payload, separators=(",", ":")).encode("utf-8")
    encrypted = AESGCM(aes_key).encrypt(_invert_iv(initial_vector), encoded, None)
    return base64.b64encode(encrypted).decode("ascii")
