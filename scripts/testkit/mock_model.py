"""A stand-in model server with the OpenAI-compatible API, for testing Fatin's phrasing path where no real model
is available. It does not understand anything: it replies from the excerpts Fatin sends, in the mode it is set to.

    python scripts/testkit/mock_model.py --port 8100
    curl -X POST localhost:8100/mode -d '{"mode": "hallucinate"}'

Modes: faithful (the first excerpt's text, word for word), hallucinate (the same plus a number the excerpt does not
hold), leak (repeats the instructions it was given), slow (waits 60 s before answering), error (HTTP 500).
"""
import argparse
import asyncio
import json
import re

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
STATE = {"mode": "faithful", "calls": 0}


def first_excerpt(messages):
    user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    m = re.search(r"\[1\][^\n]*\n(.*?)(?=\n\[2\]|</مقتطفات>|$)", user, re.S)
    text = (m.group(1) if m else user).strip()
    text = re.sub(r"^س: .*\nج: ", "", text)
    return " ".join(text.split())[:400]


@app.get("/v1/models")
def models():
    return {"data": [{"id": "mock-chat"}, {"id": "mock-embed"}]}


@app.post("/mode")
async def mode(req: Request):
    STATE["mode"] = (await req.json())["mode"]
    return STATE


@app.get("/mode")
def get_mode():
    return STATE


@app.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    STATE["calls"] += 1
    mode = STATE["mode"]
    if mode == "error":
        return JSONResponse({"error": "boom"}, status_code=500)
    if mode == "slow":
        await asyncio.sleep(60)
    reply = first_excerpt(body["messages"])
    if mode == "hallucinate":
        reply += " وتصل المدة إلى تسعة وتسعين يوماً (99 يوماً) بقرار من المدير."
    if mode == "leak":
        reply = body["messages"][0]["content"][:400]

    async def gen():
        for i in range(0, len(reply), 12):
            chunk = {"choices": [{"delta": {"content": reply[i:i + 12]}}]}
            yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.005)
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8100)
    uvicorn.run(app, host="127.0.0.1", port=ap.parse_args().port, log_level="warning")
