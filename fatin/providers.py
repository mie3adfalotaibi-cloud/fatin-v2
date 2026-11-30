"""Model servers behind one interface (ADR-03).

- OllamaProvider: the pilot on a single machine.
- OpenAIProvider: any server with the OpenAI-compatible API on the internal network
  (vLLM for GPU servers with request batching, llama.cpp server, TGI). Nothing leaves the network.
"""
import json
import threading
from collections.abc import Iterator

import httpx


class ModelError(RuntimeError):
    pass


class Provider:
    name = "base"

    def __init__(self, url: str, chat_model: str, embed_model: str, timeout: float = 180.0, api_key: str = "",
                 max_tokens: int = 450, num_ctx: int = 4096, keep_alive: str = "30m", embed_url: str = ""):
        self.url = url.rstrip("/")
        # embeddings may live on another server: vLLM serves the chat model, Ollama (or a second vLLM) bge-m3
        self.embed_url = (embed_url or url).rstrip("/")
        self.max_tokens, self.num_ctx, self.keep_alive = max_tokens, num_ctx, keep_alive
        self.chat_model, self.embed_model = chat_model, embed_model
        self.timeout = timeout
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(timeout=timeout, headers=self.headers,
                                    limits=httpx.Limits(max_connections=64, max_keepalive_connections=16))
        self._lock = threading.Lock()

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError

    def chat_stream(self, messages: list[dict], model: str | None = None) -> Iterator[str]:
        raise NotImplementedError

    def health(self) -> dict:
        raise NotImplementedError

    def models(self) -> list[str]:
        return []


class OllamaProvider(Provider):
    name = "ollama"

    def embed(self, texts):
        try:
            r = self._client.post(f"{self.embed_url}/api/embed", json={"model": self.embed_model, "input": texts})
            r.raise_for_status()
            return r.json()["embeddings"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ModelError(f"embedding failed: {exc}") from exc

    def chat_stream(self, messages, model=None):
        model = model or self.chat_model
        body = {"model": model, "messages": messages, "stream": True, "keep_alive": self.keep_alive,
                "options": {"temperature": 0.1, "num_ctx": self.num_ctx, "num_predict": self.max_tokens}}
        if model.startswith("qwen3"):
            body["think"] = False
        try:
            with self._client.stream("POST", f"{self.url}/api/chat", json=body) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise ModelError(chunk["error"])
                    piece = chunk.get("message", {}).get("content", "")
                    if piece:
                        yield piece
                    if chunk.get("done"):
                        break
        except (httpx.HTTPError, ValueError) as exc:
            raise ModelError(f"chat failed: {exc}") from exc

    def models(self):
        r = self._client.get(f"{self.url}/api/tags", timeout=5)
        return [m["name"] for m in r.json().get("models", [])]

    def health(self):
        try:
            names = set(self.models())
            norm = lambda n: n if ":" in n else n + ":latest"
            return {"server": True, "chat_model": norm(self.chat_model) in names,
                    "embed_model": norm(self.embed_model) in names, "available": sorted(names)}
        except Exception:
            return {"server": False, "chat_model": False, "embed_model": False, "available": []}


class OpenAIProvider(Provider):
    name = "openai"

    def embed(self, texts):
        try:
            r = self._client.post(f"{self.embed_url}/v1/embeddings", json={"model": self.embed_model, "input": texts})
            r.raise_for_status()
            return [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ModelError(f"embedding failed: {exc}") from exc

    def chat_stream(self, messages, model=None):
        body = {"model": model or self.chat_model, "messages": messages, "stream": True, "temperature": 0.1,
                "max_tokens": self.max_tokens}
        if "qwen3" in body["model"].lower():          # no reasoning pass: it only delays the first word
            body["chat_template_kwargs"] = {"enable_thinking": False}
        try:
            with self._client.stream("POST", f"{self.url}/v1/chat/completions", json=body) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    for ch in chunk.get("choices", []):
                        piece = (ch.get("delta") or {}).get("content") or ""
                        if piece:
                            yield piece
        except (httpx.HTTPError, ValueError) as exc:
            raise ModelError(f"chat failed: {exc}") from exc

    def models(self):
        r = self._client.get(f"{self.url}/v1/models", timeout=5)
        return [m["id"] for m in r.json().get("data", [])]

    def health(self):
        try:
            names = set(self.models())
            return {"server": True, "chat_model": self.chat_model in names, "embed_model": self.embed_model in names,
                    "available": sorted(names)}
        except Exception:
            return {"server": False, "chat_model": False, "embed_model": False, "available": []}


def make_provider(cfg) -> Provider:
    cls = {"ollama": OllamaProvider, "openai": OpenAIProvider}.get(cfg.provider)
    if cls is None:
        raise ValueError(f"unknown FATIN_PROVIDER: {cfg.provider}")
    return cls(cfg.model_url, cfg.chat_model, cfg.embed_model, cfg.llm_timeout, cfg.model_api_key,
               max_tokens=cfg.max_tokens, num_ctx=cfg.num_ctx, keep_alive=cfg.keep_alive, embed_url=cfg.embed_url)
