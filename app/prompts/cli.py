"""`python -m app.prompts vars|render|push`: a thin adapter. Parses and asks; the registry
validates; `push` hands a local template to Langfuse (step 10b)."""

import argparse
import sys
from collections.abc import Callable

from app.config import get_settings
from app.prompts.registry import PromptNotFound, PromptSpec, PromptVariableError, get_prompt


def parse_vars(pairs: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key.strip():
            raise PromptVariableError(f"--var expects KEY=VALUE, got {pair!r}")
        values[key.strip()] = value.strip()
    return values


def ask_missing(
    spec: PromptSpec, values: dict[str, str], ask: Callable[[str], str]
) -> dict[str, str]:
    for var in spec.variables:
        if var.name in values:
            continue
        choices = f" ({'/'.join(var.choices)})" if var.choices else ""
        default = f" [{var.default}]" if var.default is not None else ""
        answer = ask(f"{var.name} - {var.description}{choices}{default}: ").strip()
        if answer:  # Enter keeps the default
            values[var.name] = answer
    return values


def collect_values(
    spec: PromptSpec, cli_pairs: list[str], *, ask: Callable[[str], str] | None = None
) -> dict[str, str]:
    """Precedence (low -> high): defaults < APP_PROMPT_VARS < interactive answers < --var."""
    from_flags = parse_vars(cli_pairs)
    asked = ask_missing(spec, dict(from_flags), ask) if ask else from_flags
    values = {**get_settings().prompt_vars, **asked, **from_flags}
    spec.resolve(values)  # fail early, before any model call
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.prompts")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("vars", "render"):
        p = sub.add_parser(cmd)
        p.add_argument("prompt", nargs="?", default="support_system")
        p.add_argument("--version", default=None, help="default: APP_PROMPT_VERSION")
        if cmd == "render":
            p.add_argument("--var", action="append", default=[], metavar="KEY=VALUE")
            p.add_argument("--no-input", action="store_true", help="never ask; fail on missing")
    push_p = sub.add_parser("push", help="create a Langfuse prompt version from a local file")
    push_p.add_argument("prompt", nargs="?", default="support_system")
    push_p.add_argument("--version", default=None, help="default: APP_PROMPT_VERSION")
    push_p.add_argument(
        "--label", action="append", default=[], help="default: APP_PROMPT_LABEL (repeatable)"
    )
    args = parser.parse_args(argv)
    if args.command == "push":
        return _push(args.prompt, args.version, args.label)
    try:
        spec = get_prompt(args.prompt, args.version)
        if args.command == "vars":
            for v in spec.variables:
                choices = list(v.choices) or "-"
                print(f"{v.name:20} default={v.default!r:26} choices={choices}  {v.description}")
            return 0
        # Only ask when a human is at a terminal: CI and pipes must never hang on input().
        interactive = not args.no_input and sys.stdin.isatty()
        values = collect_values(spec, args.var, ask=input if interactive else None)
        rendered = spec.render(values)
    except (PromptVariableError, PromptNotFound) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"# {rendered.version_id}", file=sys.stderr)  # metadata on stderr, prompt on stdout
    print(rendered.text)
    return 0


def _push(name: str, version: str | None, labels: list[str]) -> int:
    from app.observability import build_langfuse_client  # only this command needs langfuse
    from app.prompts.remote import push

    s = get_settings()
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        print("error: LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are not set", file=sys.stderr)
        return 2
    try:
        spec = get_prompt(name, version)
    except PromptNotFound as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    # Prompt API only: no span export from a CLI command.
    client = build_langfuse_client(s.model_copy(update={"prompt_source": "langfuse"}))
    if client is None:  # unreachable: prompt_source is "langfuse"
        return 2
    labels = labels or [s.prompt_label]
    remote_version = push(client, spec, labels=labels)
    print(f"pushed {spec.name}@{spec.version}#{spec.sha256} -> Langfuse v{remote_version} {labels}")
    return 0
