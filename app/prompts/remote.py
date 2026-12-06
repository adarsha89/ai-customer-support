"""Langfuse as a prompt source (step 10b). The local file stays the fallback and the review copy.

Local templates use `$var` (string.Template), Langfuse uses `{{var}}`. The conversion is
lossless both ways (tested), so a template pushed from v3 comes back with the same
sha256 and the same version_id hash. Validation of operator values stays local, in
PromptSpec: Langfuse stores text, it doesn't enforce our allow-lists.

The client is passed in, so tests use a fake and nothing here opens a socket.
"""

import logging
import re
from dataclasses import replace
from string import Template
from typing import TYPE_CHECKING, Any

from app.prompts.registry import PromptSpec

if TYPE_CHECKING:  # typing only: importing app.prompts never loads the Langfuse SDK
    from langfuse import Langfuse

logger = logging.getLogger(__name__)

_LOCAL_VAR = re.compile(r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})")
# group 2 peeks at the next character: `${var}` only where `$var` would swallow it.
_REMOTE_VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}(?=([A-Za-z0-9_])?)")


def to_langfuse(template: str) -> str:
    """`$var` / `${var}` -> `{{var}}`. Refuses text that wouldn't round-trip."""
    if "{{" in template or "}}" in template or "$$" in template:
        raise ValueError("template contains '{{', '}}' or '$$': it would not round-trip")
    return _LOCAL_VAR.sub(lambda m: "{{" + (m.group(1) or m.group(2)) + "}}", template)


def from_langfuse(text: str) -> str:
    """`{{var}}` -> `$var`. A literal `$` typed in the Langfuse UI becomes `$$` (stays text)."""
    return _REMOTE_VAR.sub(
        lambda m: f"${{{m.group(1)}}}" if m.group(2) else f"${m.group(1)}",
        text.replace("$", "$$"),
    )


def push(
    client: "Langfuse", spec: PromptSpec, *, labels: list[str], commit_message: str = ""
) -> int:
    """Create a new Langfuse prompt version from a local template; returns its version."""
    created = client.create_prompt(
        name=spec.name,
        prompt=to_langfuse(spec.template),
        type="text",
        labels=labels,
        tags=[spec.version],  # which local file it came from
        commit_message=commit_message or f"{spec.name}@{spec.version}#{spec.sha256}",
    )
    return int(created.version)


def fetch(
    client: "Langfuse", local: PromptSpec, *, label: str, cache_ttl_s: int
) -> tuple[PromptSpec, Any]:
    """The labelled Langfuse version as a PromptSpec, plus the prompt client to link.

    Falls back to `local` (and returns no prompt to link) when Langfuse is unreachable,
    or when the remote text doesn't fit the local variables: startup never fails here.
    """
    try:
        remote = client.get_prompt(
            local.name,
            label=label,
            type="text",
            cache_ttl_seconds=cache_ttl_s,
            fallback=to_langfuse(local.template),  # used only with no cache AND no API
        )
    except Exception:
        logger.warning("Langfuse prompt fetch failed; using local %s", local.version)
        return local, None
    if getattr(remote, "is_fallback", False):
        logger.warning("Langfuse unreachable; using local %s (not linked)", local.version)
        return local, None
    template = from_langfuse(str(remote.prompt))
    placeholders = set(Template(template).get_identifiers())
    declared = {v.name for v in local.variables}
    if not placeholders <= declared:
        logger.warning(
            "Langfuse %s v%s uses undeclared variables %s; using local %s",
            local.name,
            remote.version,
            sorted(placeholders - declared),
            local.version,
        )
        return local, None
    return replace(local, version=f"lf{remote.version}", template=template), remote
