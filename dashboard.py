import os

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://api:8000")

st.title("Ask the AI")

question = st.text_input("Your question")
if st.button("Ask") and question:
    with st.spinner("Thinking..."):
        r = requests.post(f"{API_URL}/ask", json={"question": question}, timeout=120)
        if r.ok:
            st.success(r.json()["answer"])
        else:
            st.error(r.json().get("detail", r.text))

st.subheader("Recent questions")
try:
    items = requests.get(f"{API_URL}/history", timeout=30).json()
except requests.RequestException:
    st.info("API is starting up — refresh in a few seconds.")
    items = []
for item in items:
    st.markdown(f"**Q:** {item['question']}\n\n**A:** {item['answer']}")
