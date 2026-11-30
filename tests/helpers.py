import json

from fastapi.testclient import TestClient

from fatin.api import create_app

H = {"X-Fatin": "1"}
PW = "Strong-pass-123"


def client(engine, auth=None) -> TestClient:
    return TestClient(create_app(engine.cfg, engine, auth))


def login(c: TestClient, store, username="emp", role="user") -> TestClient:
    if not store.list_users() or username not in {u["username"] for u in store.list_users()}:
        store.create_user(username, username, PW, role)
    r = c.post("/api/login", json={"username": username, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    return c


def events(resp) -> list[tuple[str, dict]]:
    out = []
    for block in resp.text.strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.split("\n") if ": " in l)
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def ask(c: TestClient, question, **extra) -> dict:
    r = c.post("/api/chat", json={"question": question, **extra}, headers=H)
    assert r.status_code == 200, r.text
    ev = events(r)
    meta = next(d for e, d in ev if e == "meta")
    text = "".join(d["t"] for e, d in ev if e == "token")
    for e, d in ev:
        if e == "replace":
            text = d["text"]
    return {"meta": meta, "text": text, "events": ev}
