"""12c: critical journeys through the real UI and the real API (scripted agent).

A few journeys only; everything else is covered by unit tests. User-facing locators and
web-first assertions (expect(...) retries until the timeout); no fixed sleeps.
Run: uv run pytest tests/e2e -m e2e --browser chromium --tracing retain-on-failure

Mocking plan: only the agent is scripted (tests/e2e/fake_api.py). The browser, the
Streamlit app, the HTTP client, the API (auth, validation, rate limit, feedback
ownership) are real, as subprocesses on free ports.
"""

import httpx
from playwright.sync_api import Page, expect

from tests.e2e.fake_api import ORDER

PLACEHOLDER = "Ask about an order, a refund or our policies"
TIMEOUT_MS = 20_000  # first render of a Streamlit page can be slow on CI


def ask(page: Page, text: str) -> None:
    box = page.get_by_placeholder(PLACEHOLDER)
    box.fill(text)
    box.press("Enter")


def test_policy_question_shows_answer_and_sources(page: Page, ui_url: str) -> None:
    page.goto(ui_url)
    ask(page, "How long do I have to return an item?")
    expect(page.get_by_text("within 30 days of delivery")).to_be_visible(timeout=TIMEOUT_MS)
    page.get_by_text("Sources and tools used").click()
    expect(page.get_by_text("search_policies")).to_be_visible()
    expect(page.get_by_text("return_policy.md — Return window")).to_be_visible()


def test_cancel_needs_a_preview_then_an_explicit_yes(page: Page, ui_url: str) -> None:
    page.goto(ui_url)
    ask(page, f"Please cancel my order {ORDER}")
    expect(page.get_by_text("can be cancelled. Reply yes to confirm.")).to_be_visible(
        timeout=TIMEOUT_MS
    )
    expect(page.get_by_text("has been cancelled")).to_have_count(0)  # not before the yes
    ask(page, "yes")
    expect(page.get_by_text(f"Your order {ORDER} has been cancelled.")).to_be_visible(
        timeout=TIMEOUT_MS
    )


def test_thumbs_down_reaches_the_api(page: Page, ui_url: str, api_url: str) -> None:
    before = len(httpx.get(f"{api_url}/_test/feedback").json())
    page.goto(ui_url)
    ask(page, "What is your return policy?")
    expect(page.get_by_text("within 30 days of delivery")).to_be_visible(timeout=TIMEOUT_MS)
    page.get_by_label("Thumbs down").last.click()  # aria-label of st.feedback
    expect(page.get_by_text("Thanks for your feedback!")).to_be_visible(timeout=TIMEOUT_MS)
    sent = httpx.get(f"{api_url}/_test/feedback").json()
    assert len(sent) == before + 1
    assert sent[-1]["value"] == 0
