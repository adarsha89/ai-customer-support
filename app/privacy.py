"""PII masking (step 12g): one pure function shared by trace export and logging.

What is masked:
- email addresses anywhere in the text                    -> <email>
- the value of a "name" / "email" field in JSON-ish text  -> <name> / <email>
  (tool results such as get_customer_details carry {"name": "Jane Doe", ...})

What stays: customer/order IDs (pseudonymous, needed to debug a trace), amounts, dates.
Free-text names typed by a customer ("I'm Jane") are not detectable without NER; that's
a known gap, documented in the README.

No third-party imports: the logging filter and the Langfuse hook both depend on this
module, never the other way round.
"""

import logging
import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
EMAIL_MASK = "<email>"
NAME_MASK = "<name>"
# "name": "Jane Doe" | 'name': 'Jane Doe' | name='Jane Doe' (JSON, Python repr, pydantic repr).
# Also escaped JSON inside a JSON string ({\"name\": ...}), as in span attributes.
# The lookbehind stops "username"/"trace_name" from matching.
_FIELD = re.compile(
    r"(?P<key>(?<![\w-])\\?[\"']?(?P<field>name|email)\\?[\"']?\s*[:=]\s*)"
    r"(?P<q>\\?[\"'])(?P<value>(?:(?!(?P=q)).)*)(?P=q)",
    re.IGNORECASE,
)
# Tool calls are {"name": "get_order_status", ...}: identifiers are not people's names.
_IDENTIFIER = re.compile(r"^[a-z0-9_.:-]*$")


def _field(match: re.Match[str]) -> str:
    field, value = match["field"].lower(), match["value"]
    if field == "name" and _IDENTIFIER.match(value):
        return match[0]
    mask = NAME_MASK if field == "name" else EMAIL_MASK
    return f"{match['key']}{match['q']}{mask}{match['q']}"


def mask_text(text: str) -> str:
    """Idempotent: mask_text(mask_text(x)) == mask_text(x)."""
    return EMAIL.sub(EMAIL_MASK, _FIELD.sub(_field, text))


def contains_pii(text: str) -> bool:
    return mask_text(text) != text


class PiiLogFilter(logging.Filter):
    """Masks the *formatted* message of every record that passes through a handler.

    Attach it to handlers (not loggers): a logger filter only sees records logged on that
    exact logger, a handler filter sees everything the handler writes.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        masked = mask_text(message)
        if masked != message:
            record.msg, record.args = masked, None
        return True  # never drop a record, only rewrite it


def install_log_masking(logger: logging.Logger | None = None) -> None:
    """Add PiiLogFilter to every handler of `logger` (root by default). Idempotent."""
    target = logger or logging.getLogger()
    if not target.handlers:  # nothing configured yet: give it one handler to filter
        target.addHandler(logging.StreamHandler())
    for handler in target.handlers:
        if not any(isinstance(f, PiiLogFilter) for f in handler.filters):
            handler.addFilter(PiiLogFilter())
