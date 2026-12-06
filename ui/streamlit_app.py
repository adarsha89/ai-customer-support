"""Chat UI. Talks to the API over HTTP only; it never imports the agent."""

import uuid

import httpx
import streamlit as st

from ui.api_client import ApiError, ChatReply, send_feedback, send_message
from ui.config import UISettings


@st.cache_resource
def http_client(base_url: str, timeout_s: float) -> httpx.Client:
    # One pooled client per (url, timeout) for the whole Streamlit server, not per rerun.
    return httpx.Client(base_url=base_url, timeout=timeout_s)


def new_conversation() -> None:
    st.session_state.session_id = uuid.uuid4().hex  # 32 chars, matches the API's pattern
    st.session_state.messages = []


def render_details(reply: ChatReply) -> None:
    if not (reply.sources or reply.tools_used):
        return
    with st.expander("Sources and tools used"):
        for t in reply.tools_used:
            st.write(f"🔧 `{t.name}`" + (" (failed)" if t.is_error else ""))
        for s in reply.sources:
            st.write(f"📄 {s.source} — {s.section}")


def render_feedback(index: int, reply: ChatReply, customer: str) -> None:
    """12d: thumbs under an answer that has a trace (tracing on). Sent once per answer."""
    if reply.trace_id is None:
        return
    key = f"feedback-{st.session_state.session_id}-{index}"
    value = st.feedback("thumbs", key=key)
    sent: set[str] = st.session_state.setdefault("feedback_sent", set())
    if value is not None and key not in sent:
        ok = send_feedback(
            http_client(settings.api_url, settings.timeout_s),
            token=settings.demo_tokens[customer].get_secret_value(),
            trace_id=reply.trace_id,
            value=value,
        )
        if ok:
            sent.add(key)
            st.caption("Thanks for your feedback!")


settings = UISettings()
st.set_page_config(page_title="ShopCo Support", page_icon="💬")
st.title("ShopCo Support")

if not settings.demo_tokens:
    st.error("No demo customers configured. Set APP_API_TOKENS in .env.")
    st.stop()

with st.sidebar:
    customer = st.selectbox("Signed in as (demo login)", sorted(settings.demo_tokens))
    st.button("New conversation", on_click=new_conversation)

# A different customer must never see the previous customer's conversation.
if st.session_state.get("customer") != customer or "messages" not in st.session_state:
    st.session_state.customer = customer
    new_conversation()

for i, m in enumerate(st.session_state.messages):
    with st.chat_message(m["role"]):
        if m.get("error"):
            st.error(m["content"])
        else:
            st.markdown(m["content"])
        if m.get("reply"):
            render_details(m["reply"])
            render_feedback(i, m["reply"], customer)

if prompt := st.chat_input("Ask about an order, a refund or our policies", max_chars=2000):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"), st.spinner("Thinking..."):
        try:
            reply = send_message(
                http_client(settings.api_url, settings.timeout_s),
                token=settings.demo_tokens[customer].get_secret_value(),
                session_id=st.session_state.session_id,
                message=prompt,
            )
        except ApiError as e:
            st.error(e.user_message)
            st.session_state.messages.append(
                {"role": "assistant", "content": e.user_message, "error": True}
            )
        else:
            st.markdown(reply.answer)
            render_details(reply)
            st.session_state.messages.append(
                {"role": "assistant", "content": reply.answer, "reply": reply}
            )
            render_feedback(len(st.session_state.messages) - 1, reply, customer)
