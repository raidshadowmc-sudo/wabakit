"""Configuration settings for Meta Business Platform and WhatsApp Cloud API."""

from __future__ import annotations

import os
from pydantic import BaseModel, Field, SecretStr


class MetaSettings(BaseModel):
    """Typed Meta Business Platform & WhatsApp Cloud API credentials."""

    graph_api_version: str = Field(default="v21.0")
    graph_base_url: str = Field(default="https://graph.facebook.com")
    app_id: str = Field(default="")
    app_secret: SecretStr = Field(default=SecretStr(""))
    verify_token: SecretStr = Field(default=SecretStr(""))
    access_token: SecretStr = Field(default=SecretStr(""))
    waba_id: str = Field(default="")
    phone_number_id: str = Field(default="")
    flow_private_key_pem: SecretStr | None = None
    db_path: str = Field(default="wabakit_events.db")

    @property
    def api_root(self) -> str:
        return f"{self.graph_base_url.rstrip('/')}/{self.graph_api_version.strip('/')}"

    @classmethod
    def from_env(cls) -> "MetaSettings":
        return cls(
            graph_api_version=os.getenv("META_GRAPH_VERSION", "v21.0"),
            graph_base_url=os.getenv("META_GRAPH_BASE_URL", "https://graph.facebook.com"),
            app_id=os.getenv("META_APP_ID", ""),
            app_secret=SecretStr(os.getenv("META_APP_SECRET", "")),
            verify_token=SecretStr(os.getenv("META_VERIFY_TOKEN", "")),
            access_token=SecretStr(os.getenv("META_ACCESS_TOKEN", "")),
            waba_id=os.getenv("META_WABA_ID", ""),
            phone_number_id=os.getenv("META_PHONE_NUMBER_ID", ""),
            db_path=os.getenv("WABAKIT_DB_PATH", "wabakit_events.db"),
        )
