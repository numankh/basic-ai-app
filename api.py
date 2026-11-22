import os
from contextlib import asynccontextmanager

import openai
import psycopg
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

DATABASE_URL = os.environ["DATABASE_URL"]
MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")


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
def ask(body: Ask, x_openai_key: str | None = Header(default=None)):
    # Each caller supplies their own OpenAI key. It is used for this request only:
    # never stored, never logged, and there is no fallback to a server-side key.
    if not x_openai_key:
        raise HTTPException(status_code=401, detail="Missing OpenAI API key (X-OpenAI-Key header).")
    client = openai.OpenAI(api_key=x_openai_key)
    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "user", "content": body.question}],
        )
    except openai.AuthenticationError:
        raise HTTPException(status_code=401, detail="Invalid OpenAI API key.")
    except openai.RateLimitError:
        raise HTTPException(status_code=429, detail="OpenAI rate limit or quota exceeded for this key.")
    except openai.OpenAIError as e:
        raise HTTPException(status_code=502, detail=f"LLM error: {type(e).__name__}")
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
