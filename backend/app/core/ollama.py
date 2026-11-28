"""Minimal Ollama client: structured JSON chat (optionally with images), model pull and unload."""
from __future__ import annotations

import base64
import json
import logging
import re
import shutil
import subprocess
import time
from typing import Callable

import httpx

from . import config

log = logging.getLogger("lvi.ollama")

_client = httpx.Client(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(600.0, connect=5.0))
_no_think_param: set[str] = set()


class OllamaError(RuntimeError):
    pass


def is_up() -> bool:
    try:
        return _client.get("/api/version", timeout=3.0).status_code == 200
    except httpx.HTTPError:
        return False


def ensure_running() -> None:
    """Start `ollama serve` if the server is not reachable."""
    if is_up():
        return
    exe = shutil.which("ollama")
    if not exe:
        raise OllamaError("Ollama is not installed or not on PATH. Install it from https://ollama.com")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    for _ in range(40):
        time.sleep(0.5)
        if is_up():
            return
    raise OllamaError(f"Ollama did not start at {config.OLLAMA_URL}")


def list_models() -> list[dict]:
    try:
        r = _client.get("/api/tags", timeout=5.0)
        r.raise_for_status()
        return r.json().get("models", [])
    except httpx.HTTPError:
        return []


def has_model(name: str) -> bool:
    wanted = name if ":" in name else f"{name}:latest"
    return any(m.get("name") == wanted or m.get("model") == wanted for m in list_models())


def pull(name: str, on_progress: Callable[[float, str], None] | None = None) -> None:
    """Download a model, reporting byte progress."""
    try:
        with _client.stream("POST", "/api/pull", json={"model": name, "stream": True}, timeout=None) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                ev = json.loads(line)
                if ev.get("error"):
                    raise OllamaError(f"Could not download {name}: {ev['error']}")
                if on_progress:
                    total, done = ev.get("total") or 0, ev.get("completed") or 0
                    frac = done / total if total else 0.0
                    on_progress(frac, ev.get("status", ""))
    except httpx.HTTPError as exc:
        raise OllamaError(f"Could not download {name}: {exc}") from exc


def loaded() -> list[dict]:
    try:
        r = _client.get("/api/ps", timeout=5.0)
        r.raise_for_status()
        return r.json().get("models", [])
    except httpx.HTTPError:
        return []


def unload(model: str) -> None:
    try:
        _client.post("/api/generate", json={"model": model, "keep_alive": 0}, timeout=30.0)
    except httpx.HTTPError:
        pass


def unload_all(except_model: str | None = None) -> list[str]:
    freed = []
    for m in loaded():
        name = m.get("name") or m.get("model")
        if name and name != except_model:
            unload(name)
            freed.append(name)
    return freed


def _parse_json(text: str) -> dict:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start:end + 1])
    raise json.JSONDecodeError("no JSON object in model output", text, 0)


def chat_json(model: str, system: str, user: str, schema: dict, images: list[bytes] | None = None,
              temperature: float = 0.2, num_predict: int = 700, retries: int = 2) -> dict:
    """One chat turn constrained to `schema`. Returns the parsed object."""
    message: dict = {"role": "user", "content": user}
    if images:
        message["images"] = [base64.b64encode(b).decode("ascii") for b in images]
    body: dict = {
        "model": model,
        "messages": [{"role": "system", "content": system}, message],
        "stream": False,
        "format": schema,
        "keep_alive": "15m",
        "options": {"num_ctx": config.OLLAMA_NUM_CTX, "temperature": temperature, "num_predict": num_predict},
    }
    if model not in _no_think_param:
        body["think"] = False
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            r = _client.post("/api/chat", json=body)
            if r.status_code == 400 and "think" in r.text.lower() and "think" in body:
                _no_think_param.add(model)
                body.pop("think")
                r = _client.post("/api/chat", json=body)
            if r.status_code == 404:
                raise OllamaError(f"Model {model} is not installed in Ollama")
            r.raise_for_status()
            content = r.json().get("message", {}).get("content", "")
            return _parse_json(content)
        except OllamaError:
            raise
        except (httpx.HTTPError, json.JSONDecodeError, KeyError) as exc:
            last = exc
            log.warning("ollama call failed (attempt %d): %s", attempt + 1, exc)
            body["options"]["temperature"] = min(0.6, temperature + 0.15 * (attempt + 1))
            time.sleep(1.0)
    raise OllamaError(f"Ollama call to {model} failed: {last}")
