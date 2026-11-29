"""Upstream adapters. OpenAI-compatible upstreams are proxied as-is; Anthropic is translated both ways."""
from __future__ import annotations

import asyncio
import json
import random
import time
from dataclasses import dataclass, field
from typing import AsyncIterator

import httpx

from .. import settings_store as S


@dataclass
class Result:
    status: int
    body: dict | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    error: str = ""
    bytes_out: int = 0


@dataclass
class StreamState:
    input_tokens: int = 0
    output_tokens: int = 0
    chars: int = 0
    status: int = 200
    error: str = ""
    bytes_out: int = 0
    extra: dict = field(default_factory=dict)


class UpstreamUnavailable(Exception):
    pass


def est_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def prompt_text(messages: list) -> str:
    out = []
    for m in messages or []:
        c = m.get("content")
        if isinstance(c, str):
            out.append(c)
        elif isinstance(c, list):
            out.extend(p.get("text", "") for p in c if isinstance(p, dict))
    return "\n".join(out)


OPENAI_COMPAT = {
    "openai": lambda: (S.get("openai_base_url"), S.get("openai_api_key")),
    "openrouter": lambda: (S.get("openrouter_base_url"), S.get("openrouter_api_key")),
    "google": lambda: (S.get("google_base_url"), S.get("google_api_key")),
    "ollama": lambda: ((S.get("ollama_url").rstrip("/") + "/v1") if S.get("ollama_url") else "", "ollama"),
}


def anthropic_url() -> str:
    return S.get("anthropic_base_url").rstrip("/") + "/v1/messages"


def configured(provider: str) -> bool:
    if provider == "anthropic":
        return bool(S.get("anthropic_api_key"))
    if provider == "simulated":
        return bool(S.get("allow_simulated"))
    if provider in OPENAI_COMPAT:
        base, key = OPENAI_COMPAT[provider]()
        return bool(base and key)
    return False


def _timeout() -> httpx.Timeout:
    return httpx.Timeout(float(S.get("upstream_timeout_s")), connect=10.0)


# ---------------------------------------------------------------- OpenAI-compatible
async def openai_call(provider: str, upstream_model: str, body: dict) -> Result:
    base, key = OPENAI_COMPAT[provider]()
    payload = {**body, "model": upstream_model, "stream": False}
    async with httpx.AsyncClient(timeout=_timeout()) as c:
        r = await c.post(f"{base}/chat/completions", json=payload, headers={"Authorization": f"Bearer {key}"})
    try:
        data = r.json()
    except ValueError:
        data = {"error": {"message": r.text[:300]}}
    u = data.get("usage") or {}
    return Result(status=r.status_code, body=data, input_tokens=int(u.get("prompt_tokens") or 0),
                  output_tokens=int(u.get("completion_tokens") or 0), bytes_out=len(r.content),
                  error="" if r.status_code < 400 else str((data.get("error") or {}).get("message", ""))[:300])


async def openai_stream(provider: str, upstream_model: str, body: dict, st: StreamState) -> AsyncIterator[bytes]:
    base, key = OPENAI_COMPAT[provider]()
    payload = {**body, "model": upstream_model, "stream": True}
    payload.setdefault("stream_options", {"include_usage": True})
    async with httpx.AsyncClient(timeout=_timeout()) as c:
        async with c.stream("POST", f"{base}/chat/completions", json=payload,
                            headers={"Authorization": f"Bearer {key}"}) as r:
            st.status = r.status_code
            if r.status_code >= 400:
                raw = await r.aread()
                st.error = raw.decode(errors="replace")[:300]
                yield f"data: {json.dumps({'error': {'message': st.error, 'code': r.status_code}})}\n\n".encode()
                return
            async for line in r.aiter_lines():
                if not line:
                    continue
                st.bytes_out += len(line) + 1
                if line.startswith("data:"):
                    d = line[5:].strip()
                    if d and d != "[DONE]":
                        try:
                            j = json.loads(d)
                            u = j.get("usage")
                            if u:
                                st.input_tokens = int(u.get("prompt_tokens") or st.input_tokens)
                                st.output_tokens = int(u.get("completion_tokens") or st.output_tokens)
                            for ch in j.get("choices") or []:
                                st.chars += len(((ch.get("delta") or {}).get("content")) or "")
                        except ValueError:
                            pass
                yield (line + "\n\n").encode()


# ---------------------------------------------------------------- Anthropic translation
def _to_anthropic(upstream_model: str, body: dict, stream: bool) -> dict:
    system, msgs = [], []
    for m in body.get("messages") or []:
        role, content = m.get("role"), m.get("content")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if role == "system":
            system.append(content or "")
        elif role in ("user", "assistant"):
            msgs.append({"role": role, "content": content or ""})
    out = {"model": upstream_model, "messages": msgs, "stream": stream,
           "max_tokens": int(body.get("max_tokens") or body.get("max_completion_tokens") or 1024)}
    if system:
        out["system"] = "\n\n".join(system)
    for k in ("temperature", "top_p"):
        if body.get(k) is not None:
            out[k] = body[k]
    if body.get("stop"):
        out["stop_sequences"] = body["stop"] if isinstance(body["stop"], list) else [body["stop"]]
    return out


def _ahead() -> dict:
    return {"x-api-key": S.get("anthropic_api_key"), "anthropic-version": "2023-06-01", "content-type": "application/json"}


_STOP = {"end_turn": "stop", "max_tokens": "length", "stop_sequence": "stop", "tool_use": "tool_calls"}


async def anthropic_call(model: str, upstream_model: str, body: dict) -> Result:
    async with httpx.AsyncClient(timeout=_timeout()) as c:
        r = await c.post(anthropic_url(), json=_to_anthropic(upstream_model, body, False), headers=_ahead())
    try:
        data = r.json()
    except ValueError:
        data = {"error": {"message": r.text[:300]}}
    if r.status_code >= 400:
        msg = str((data.get("error") or {}).get("message", ""))[:300]
        return Result(status=r.status_code, body={"error": {"message": msg, "type": "upstream_error"}}, error=msg,
                      bytes_out=len(r.content))
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    u = data.get("usage") or {}
    tin, tout = int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)
    return Result(status=200, input_tokens=tin, output_tokens=tout, bytes_out=len(r.content), body={
        "id": data.get("id", ""), "object": "chat.completion", "created": int(time.time()), "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                     "finish_reason": _STOP.get(data.get("stop_reason"), "stop")}],
        "usage": {"prompt_tokens": tin, "completion_tokens": tout, "total_tokens": tin + tout}})


def _chunk(cid: str, model: str, delta: dict, finish: str | None = None, usage: dict | None = None) -> bytes:
    j = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}] if usage is None else []}
    if usage is not None:
        j["usage"] = usage
    return f"data: {json.dumps(j)}\n\n".encode()


async def anthropic_stream(model: str, upstream_model: str, body: dict, st: StreamState) -> AsyncIterator[bytes]:
    cid = "chatcmpl-kst"
    async with httpx.AsyncClient(timeout=_timeout()) as c:
        async with c.stream("POST", anthropic_url(),
                            json=_to_anthropic(upstream_model, body, True), headers=_ahead()) as r:
            st.status = r.status_code
            if r.status_code >= 400:
                raw = await r.aread()
                st.error = raw.decode(errors="replace")[:300]
                yield f"data: {json.dumps({'error': {'message': st.error, 'code': r.status_code}})}\n\n".encode()
                return
            yield _chunk(cid, model, {"role": "assistant", "content": ""})
            finish = "stop"
            async for line in r.aiter_lines():
                st.bytes_out += len(line) + 1
                if not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except ValueError:
                    continue
                t = ev.get("type")
                if t == "message_start":
                    m = ev.get("message") or {}
                    cid = m.get("id", cid)
                    st.input_tokens = int((m.get("usage") or {}).get("input_tokens") or 0)
                elif t == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                    txt = ev["delta"].get("text", "")
                    st.chars += len(txt)
                    yield _chunk(cid, model, {"content": txt})
                elif t == "message_delta":
                    st.output_tokens = int((ev.get("usage") or {}).get("output_tokens") or st.output_tokens)
                    finish = _STOP.get((ev.get("delta") or {}).get("stop_reason"), "stop")
            yield _chunk(cid, model, {}, finish)
            yield _chunk(cid, model, {}, usage={"prompt_tokens": st.input_tokens, "completion_tokens": st.output_tokens,
                                                "total_tokens": st.input_tokens + st.output_tokens})
            yield b"data: [DONE]\n\n"


# ---------------------------------------------------------------- Simulated provider (demo / tests)
def _sim_text(body: dict) -> str:
    p = prompt_text(body.get("messages") or [])
    words = (p.split() or ["hello"])[:12]
    return ("[simulated] Kestrel received your request and metered it. You asked about: "
            + " ".join(words) + ". Configure a real provider key to get model output.")


async def sim_call(model: str, body: dict) -> Result:
    await asyncio.sleep(random.uniform(0.02, 0.08))
    text = _sim_text(body)
    tin, tout = est_tokens(prompt_text(body.get("messages") or [])), est_tokens(text)
    data = {"id": f"chatcmpl-sim{random.randint(10**6, 10**7)}", "object": "chat.completion", "created": int(time.time()),
            "model": model, "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": tin, "completion_tokens": tout, "total_tokens": tin + tout}}
    return Result(status=200, body=data, input_tokens=tin, output_tokens=tout, bytes_out=len(json.dumps(data)))


async def sim_stream(model: str, body: dict, st: StreamState) -> AsyncIterator[bytes]:
    text = _sim_text(body)
    st.input_tokens = est_tokens(prompt_text(body.get("messages") or []))
    yield _chunk("chatcmpl-sim", model, {"role": "assistant", "content": ""})
    for w in text.split(" "):
        await asyncio.sleep(0.005)
        st.chars += len(w) + 1
        b = _chunk("chatcmpl-sim", model, {"content": w + " "})
        st.bytes_out += len(b)
        yield b
    st.output_tokens = est_tokens(text)
    yield _chunk("chatcmpl-sim", model, {}, "stop")
    yield _chunk("chatcmpl-sim", model, {}, usage={"prompt_tokens": st.input_tokens, "completion_tokens": st.output_tokens,
                                                   "total_tokens": st.input_tokens + st.output_tokens})
    yield b"data: [DONE]\n\n"


async def test(provider: str) -> dict:
    """Cheap connectivity check used by the Settings page: lists models, no tokens spent."""
    if provider == "simulated":
        return {"ok": bool(S.get("allow_simulated")), "detail": "built in"}
    if not configured(provider):
        return {"ok": False, "detail": "not configured"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as c:
            if provider == "anthropic":
                r = await c.get(S.get("anthropic_base_url").rstrip("/") + "/v1/models", headers=_ahead())
            else:
                base, key = OPENAI_COMPAT[provider]()
                r = await c.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
        if r.status_code == 200:
            try:
                n = len(r.json().get("data") or r.json().get("models") or [])
            except ValueError:
                n = 0
            return {"ok": True, "detail": f"connected, {n} models visible" if n else "connected"}
        msg = ""
        try:
            msg = (r.json().get("error") or {}).get("message", "") if isinstance(r.json().get("error"), dict) else str(r.json().get("error", ""))
        except ValueError:
            msg = r.text[:120]
        return {"ok": False, "detail": f"HTTP {r.status_code} {msg}"[:200]}
    except httpx.HTTPError as e:
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"[:200]}
