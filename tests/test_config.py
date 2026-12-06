from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsError

from app.config import Settings

DEFAULT_CHAT_MODEL = "qwen2.5:14b-instruct"
FAKE_KEY = "sk-test-not-a-real-key"


def test_defaults_load_with_empty_environment() -> None:
    settings = Settings(_env_file=None)
    assert settings.llm_provider == "ollama"
    assert settings.chat_model == DEFAULT_CHAT_MODEL
    assert settings.embedding_model == "nomic-embed-text"
    assert settings.temperature == 0.0
    assert settings.openai_api_key is None
    assert settings.prompt_vars == {}


def test_settings_are_immutable() -> None:
    s = Settings(_env_file=None)
    with pytest.raises(ValidationError):
        s.chat_model = "something-else"


# 2. `APP_CHAT_MODEL=` (copied from .env.example) must not wipe the default.
def test_empty_env_var_keeps_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_CHAT_MODEL", "")
    assert Settings(_env_file=None).chat_model == DEFAULT_CHAT_MODEL


def test_empty_dotenv_value_keeps_default(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("APP_CHAT_MODEL=\n")
    assert Settings(_env_file=env_file).chat_model == DEFAULT_CHAT_MODEL


# 3. The key is read under both names and never leaks into repr/str/JSON.
@pytest.mark.parametrize("var", ["OPENAI_API_KEY", "APP_OPENAI_API_KEY"])
def test_openai_key_is_read_and_masked(monkeypatch: pytest.MonkeyPatch, var: str) -> None:
    monkeypatch.setenv(var, FAKE_KEY)

    s = Settings(_env_file=None)

    assert s.openai_api_key is not None
    assert s.openai_api_key.get_secret_value() == FAKE_KEY
    assert FAKE_KEY not in repr(s)
    assert FAKE_KEY not in str(s)
    assert FAKE_KEY not in s.model_dump_json()


# 4. Documented order: init kwarg > env var > .env > default.
def test_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("APP_CHAT_MODEL=from-dotenv\n")

    assert Settings(_env_file=None).chat_model == DEFAULT_CHAT_MODEL
    assert Settings(_env_file=env_file).chat_model == "from-dotenv"

    monkeypatch.setenv("APP_CHAT_MODEL", "from-env")
    assert Settings(_env_file=env_file).chat_model == "from-env"
    assert Settings(_env_file=env_file, chat_model="from-init").chat_model == "from-init"


# 5. Misconfiguration fails at startup, not on the first customer message.
def test_openai_without_key_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_LLM_PROVIDER", "openai")
    with pytest.raises(ValidationError, match="requires OPENAI_API_KEY"):
        Settings(_env_file=None)


def test_unknown_provider_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_LLM_PROVIDER", "bogus")
    with pytest.raises(ValidationError, match="llm_provider"):
        Settings(_env_file=None)


# 6. Operator prompt parameters arrive as a dict; bad JSON is a loud error.
def test_prompt_vars_json_is_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_PROMPT_VARS", '{"tone": "formal", "company_name": "Acme Ltd"}')
    assert Settings(_env_file=None).prompt_vars == {"tone": "formal", "company_name": "Acme Ltd"}


def test_prompt_vars_invalid_json_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_PROMPT_VARS", "tone=formal")
    with pytest.raises(SettingsError):  # raised while reading the source, before validation
        Settings(_env_file=None)
