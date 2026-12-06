"""UI settings. The UI knows the API's URL and, for the demo login, the per-customer tokens."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class UISettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="UI_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    api_url: str = "http://localhost:8000"
    # A little longer than the API's chat_timeout_s, so the API's 504 arrives first.
    timeout_s: float = 130.0
    # Simulated login (stand-in for real auth): the UI holds one bearer token per demo
    # customer. Reads the API's APP_API_TOKENS so both sides always agree.
    demo_tokens: dict[str, SecretStr] = Field(default={}, validation_alias="APP_API_TOKENS")
