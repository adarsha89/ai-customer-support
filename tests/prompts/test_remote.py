"""Step 10b: Langfuse as a prompt source, with the local file as fallback.

Mocking plan: FakeLangfuse records create_prompt/get_prompt calls and returns scripted
prompt objects (a real version, a fallback, an exception, a template with an unknown
variable). Real: the $var <-> {{var}} conversion, PromptSpec validation and rendering.
"""

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langfuse import Langfuse

from app.prompts.registry import PromptSpec, get_prompt
from app.prompts.remote import fetch, from_langfuse, push, to_langfuse
from tests.prompts.test_registry import VERSIONS


@dataclass
class FakeLangfuse:
    reply: Any = None
    raises: Exception | None = None
    created: list[dict[str, Any]] = field(default_factory=list)
    fetched: list[dict[str, Any]] = field(default_factory=list)

    def create_prompt(self, **kwargs: Any) -> Any:
        self.created.append(kwargs)
        return SimpleNamespace(version=7)

    def get_prompt(self, name: str, **kwargs: Any) -> Any:
        self.fetched.append({"name": name, **kwargs})
        if self.raises:
            raise self.raises
        return self.reply


def as_client(fake: FakeLangfuse) -> Langfuse:
    return cast(Langfuse, fake)


def remote(text: str, *, version: int = 3, is_fallback: bool = False) -> SimpleNamespace:
    return SimpleNamespace(prompt=text, version=version, is_fallback=is_fallback)


@pytest.fixture
def local() -> PromptSpec:
    return get_prompt("support_system", "v1")


@pytest.mark.parametrize("version", VERSIONS)
def test_every_template_round_trips(version: str) -> None:
    template = get_prompt("support_system", version).template
    converted = to_langfuse(template)
    assert "$" not in converted and "{{tone}}" in converted
    assert from_langfuse(converted) == template  # same text = same sha256 = same version_id


def test_conversion_edge_cases() -> None:
    assert to_langfuse("${tone}ly and $tone.") == "{{tone}}ly and {{tone}}."
    assert from_langfuse("{{tone}}ly and {{ tone }}.") == "${tone}ly and $tone."
    assert from_langfuse("costs $5") == "costs $$5"  # literal $ typed in the UI stays text
    with pytest.raises(ValueError, match="round-trip"):
        to_langfuse("already {{templated}}")


def test_push_sends_converted_text_labels_and_source_version(local: PromptSpec) -> None:
    fake = FakeLangfuse()
    assert push(as_client(fake), local, labels=["production"]) == 7
    [sent] = fake.created
    assert sent["prompt"] == to_langfuse(local.template)
    assert sent["labels"] == ["production"] and sent["type"] == "text"
    assert sent["tags"] == ["v1"]
    assert local.sha256 in sent["commit_message"]


def test_fetch_uses_the_labelled_version(local: PromptSpec) -> None:
    reply = remote(to_langfuse(local.template), version=3)
    fake = FakeLangfuse(reply=reply)
    spec, linked = fetch(as_client(fake), local, label="production", cache_ttl_s=60)
    assert linked is reply
    assert spec.version == "lf3"
    assert spec.sha256 == local.sha256  # same template text as the local v1
    assert spec.instructions == local.instructions  # local metadata kept
    assert spec.render().version_id.startswith(f"support_system@lf3#{local.sha256}/")
    [call] = fake.fetched
    assert call["label"] == "production" and call["cache_ttl_seconds"] == 60
    assert call["fallback"] == to_langfuse(local.template)


def test_edited_remote_text_is_used_and_validated(local: PromptSpec) -> None:
    edited = to_langfuse(local.template) + "\nAlways greet {{company_name}} customers warmly."
    spec, _ = fetch(as_client(FakeLangfuse(reply=remote(edited))), local, label="p", cache_ttl_s=1)
    assert spec.sha256 != local.sha256
    assert "Always greet ShopCo customers warmly." in spec.render().text


@pytest.mark.parametrize(
    "fake",
    [
        FakeLangfuse(raises=RuntimeError("boom")),
        FakeLangfuse(reply=remote("fallback", is_fallback=True)),
        FakeLangfuse(reply=remote("Hello {{customer_email}}")),  # undeclared variable
    ],
    ids=["api-error", "sdk-fallback", "undeclared-variable"],
)
def test_any_problem_falls_back_to_local_and_links_nothing(
    local: PromptSpec, fake: FakeLangfuse
) -> None:
    spec, linked = fetch(as_client(fake), local, label="production", cache_ttl_s=60)
    assert spec is local
    assert linked is None
