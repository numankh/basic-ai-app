import os

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://api:8000")

st.title("Ask the AI")

with st.sidebar:
    api_key = st.text_input(
        "Your OpenAI API key",
        type="password",
        placeholder="sk-...",
        help="Used only for your questions in this browser session. It is not stored.",
    )
    st.caption("Get a key at platform.openai.com/api-keys")

question = st.text_input("Your question")
if st.button("Ask", disabled=not api_key) and question:
    with st.spinner("Thinking..."):
        r = requests.post(
            f"{API_URL}/ask",
            json={"question": question},
            headers={"X-OpenAI-Key": api_key},
            timeout=120,
        )
        if r.ok:
            st.success(r.json()["answer"])
        else:
            st.error(r.json().get("detail", r.text))
if not api_key:
    st.info("Enter your OpenAI API key in the sidebar to ask a question.")

st.subheader("Recent questions")
try:
    items = requests.get(f"{API_URL}/history", timeout=30).json()
except requests.RequestException:
    st.info("API is starting up — refresh in a few seconds.")
    items = []
for item in items:
    st.markdown(f"**Q:** {item['question']}\n\n**A:** {item['answer']}")
