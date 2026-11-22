import os
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException
from openai import OpenAI
from pydantic import BaseModel

DATABASE_URL = os.environ["DATABASE_URL"]
MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

_client = None


def llm():
    # Created on first use so the API still starts (and /health works) without a key
    global _client
    if _client is None:
        _client = OpenAI()  # reads OPENAI_API_KEY from the environment
    return _client


def db():
    return psycopg.connect(DATABASE_URL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    with db() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS questions ("
            " id SERIAL PRIMARY KEY, question TEXT, answer TEXT,"
            " created_at TIMESTAMPTZ DEFAULT now())"
        )
    yield


app = FastAPI(lifespan=lifespan)


class Ask(BaseModel):
    question: str


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask")
def ask(body: Ask):
    try:
        response = llm().chat.completions.create(
            model=MODEL,
            messages=[{"role": "user", "content": body.question}],
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"LLM error: {e}")
    answer = response.choices[0].message.content
    with db() as conn:
        conn.execute(
            "INSERT INTO questions (question, answer) VALUES (%s, %s)",
            (body.question, answer),
        )
    return {"answer": answer}


@app.get("/history")
def history():
    with db() as conn:
        rows = conn.execute(
            "SELECT question, answer FROM questions ORDER BY id DESC LIMIT 20"
        ).fetchall()
    return [{"question": q, "answer": a} for q, a in rows]
