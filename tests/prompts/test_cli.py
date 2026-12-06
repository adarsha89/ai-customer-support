import json

import pytest

from app.config import get_settings
from app.prompts.cli import collect_values, main
from app.prompts.registry import PromptVariableError, get_prompt


def test_render_with_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["render", "--no-input", "--var", "tone=formal"]) == 0
    out, err = capsys.readouterr()
    assert "formal tone" in out
    assert err.startswith("# support_system@v1#")


@pytest.mark.parametrize(
    ("flag", "message"),
    [("tone=pirate", "must be one of"), ("nope=1", "unknown"), ("broken", "KEY=VALUE")],
)
def test_bad_flag_exits_2(capsys: pytest.CaptureFixture[str], flag: str, message: str) -> None:
    assert main(["render", "--no-input", "--var", flag]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert message in err


def test_unknown_prompt_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["vars", "nope"]) == 2
    assert "unknown prompt" in capsys.readouterr().err


def test_vars_lists_every_variable(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["vars"]) == 0
    out = capsys.readouterr().out
    assert all(v.name in out for v in get_prompt().variables)


def test_interactive_answers_are_used_and_empty_keeps_default() -> None:
    answers = iter(["Acme Ltd", "", "2", ""])  # company, tone (Enter), sentences, contact
    values = collect_values(get_prompt(), [], ask=lambda _prompt: next(answers))
    assert values == {"company_name": "Acme Ltd", "max_sentences": "2"}
    assert get_prompt().render(values).values["tone"] == "friendly"


def test_flags_are_not_asked_again() -> None:
    asked: list[str] = []
    collect_values(get_prompt(), ["tone=formal"], ask=lambda p: asked.append(p) or "")
    assert not any(p.startswith("tone") for p in asked)


def test_non_tty_never_asks(capsys: pytest.CaptureFixture[str]) -> None:
    # pytest's stdin is not a TTY: main() must render with defaults, not block on input()
    assert main(["render"]) == 0


def test_flag_overrides_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_PROMPT_VARS", json.dumps({"tone": "concise", "company_name": "EnvCo"}))
    get_settings.cache_clear()
    values = collect_values(get_prompt(), ["tone=formal"])
    assert values == {"tone": "formal", "company_name": "EnvCo"}


def test_invalid_env_value_fails_early(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_PROMPT_VARS", json.dumps({"tone": "pirate"}))
    get_settings.cache_clear()
    with pytest.raises(PromptVariableError):
        collect_values(get_prompt(), [])


def test_push_without_keys_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["push"]) == 2
    assert "LANGFUSE_PUBLIC_KEY" in capsys.readouterr().err


def test_push_with_keys(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    get_settings.cache_clear()
    sent: dict[str, object] = {}

    class FakeClient:
        def create_prompt(self, **kwargs: object) -> object:
            sent.update(kwargs)
            return type("P", (), {"version": 4})()

    monkeypatch.setattr("app.observability.build_langfuse_client", lambda s: FakeClient())
    assert main(["push", "--version", "v1", "--label", "prod-a"]) == 0
    assert sent["labels"] == ["prod-a"]
    assert "-> Langfuse v4 ['prod-a']" in capsys.readouterr().out
