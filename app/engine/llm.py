"""One chat call for every provider, with native tool calling, governed and metered.

Messages use one internal shape:
  {"role": "user"|"assistant"|"tool", "content": str,
   "tool_calls": [{"id", "name", "arguments": dict}]   (assistant only)
   "tool_call_id": str, "name": str}                   (tool only)
Tools: [{"name", "description", "parameters": JSON schema}]."""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from dataclasses import dataclass, field

import httpx

from .. import settings_store as S
from ..gateway import providers as P
from ..models import Person
from ..services import governance as G


@dataclass
class Reply:
    text: str = ""
    tool_calls: list = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    model: str = ""
    ms: int = 0


def _oa_messages(system: str, messages: list) -> list:
    out = [{"role": "system", "content": system}] if system else []
    for m in messages:
        if m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        elif m["role"] == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                for c in m["tool_calls"]]})
        else:
            out.append({"role": m["role"], "content": m.get("content", "")})
    return out


def _an_messages(messages: list) -> list:
    out: list = []
    for m in messages:
        if m["role"] == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif m["role"] == "assistant" and m.get("tool_calls"):
            content = [{"type": "text", "text": m["content"]}] if m.get("content") else []
            content += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]} for c in m["tool_calls"]]
            out.append({"role": "assistant", "content": content})
        else:
            if out and out[-1]["role"] == m["role"] and isinstance(out[-1]["content"], str):
                out[-1]["content"] += "\n\n" + (m.get("content") or "")
            else:
                out.append({"role": m["role"], "content": m.get("content") or ""})
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": "(start)"})
    return out


async def _openai(mp, system, messages, tools, temperature, max_tokens) -> Reply:
    base, key = P.OPENAI_COMPAT[mp.provider]()
    body = {"model": mp.upstream_model or mp.model, "messages": _oa_messages(system, messages)}
    if max_tokens:
        body["max_tokens"] = max_tokens
    if temperature is not None:
        body["temperature"] = temperature
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                            "parameters": t["parameters"]}} for t in tools]
    async with httpx.AsyncClient(timeout=P._timeout()) as c:
        r = await c.post(f"{base}/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
    if r.status_code >= 400:
        raise RuntimeError(f"{mp.provider} returned {r.status_code}: {r.text[:300]}")
    d = r.json()
    msg = (d.get("choices") or [{}])[0].get("message") or {}
    calls = []
    for c in msg.get("tool_calls") or []:
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except ValueError:
            args = {"_raw": c["function"].get("arguments")}
        calls.append({"id": c.get("id") or f"call_{len(calls)}", "name": c["function"]["name"], "arguments": args})
    u = d.get("usage") or {}
    return Reply(text=msg.get("content") or "", tool_calls=calls, input_tokens=int(u.get("prompt_tokens") or 0),
                 output_tokens=int(u.get("completion_tokens") or 0))


async def _anthropic(mp, system, messages, tools, temperature, max_tokens) -> Reply:
    body = {"model": mp.upstream_model or mp.model, "messages": _an_messages(messages), "max_tokens": max_tokens or 2048}
    if system:
        body["system"] = system
    if temperature is not None:
        body["temperature"] = temperature
    if tools:
        body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
    async with httpx.AsyncClient(timeout=P._timeout()) as c:
        r = await c.post(P.anthropic_url(), json=body, headers=P._ahead())
    if r.status_code >= 400:
        raise RuntimeError(f"anthropic returned {r.status_code}: {r.text[:300]}")
    d = r.json()
    text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
    calls = [{"id": b["id"], "name": b["name"], "arguments": b.get("input") or {}} for b in d.get("content", [])
             if b.get("type") == "tool_use"]
    u = d.get("usage") or {}
    return Reply(text=text, tool_calls=calls, input_tokens=int(u.get("input_tokens") or 0),
                 output_tokens=int(u.get("output_tokens") or 0))


# ------------------------------------------------------------------ simulated model (demo and tests)
def _tick(text: str):
    m = re.search(r"`([^`]+)`", text or "")
    return m.group(1) if m else None


SIM_TOOL_HINTS = {"web_search": ("search", "look up", "find", "latest", "news"),
                  "web_fetch": ("http://", "https://", "page", "url"),
                  "knowledge_search": ("policy", "document", "docs", "handbook", "knowledge", "our "),
                  "run_python": ("calculate", "compute", "python", "sum", "average", "plot"),
                  "http_request": ("api", "endpoint", "call "),
                  "call_agent": ("delegate", "ask the", "sub-agent"),
                  "browser_open": ("open ", "browse", "website", "test the", "check the site", "http"),
                  "files_list": ("spreadsheet", "csv", "excel", "the file", "my files", "sheet"),
                  "sandbox_python": ("in python", "python program", "python script"),
                  "sandbox_run": ("run ", "shell", "command", "install", "`")}


async def _simulated(mp, system, messages, tools, temperature, max_tokens) -> Reply:
    await asyncio.sleep(0.01)
    last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    tool_msgs = [m for m in messages if m["role"] == "tool"]
    after_last_user = messages[[i for i, m in enumerate(messages) if m["role"] == "user"][-1]:] if any(
        m["role"] == "user" for m in messages) else messages
    used = any(m["role"] == "tool" for m in after_last_user)
    if tools and not used:
        low = last_user.lower()
        for t in tools:
            if any(h in low for h in SIM_TOOL_HINTS.get(t["name"], ())):
                props = list((t["parameters"].get("properties") or {}).keys())
                arg = {props[0]: (re.search(r"https?://\S+", last_user).group(0) if t["name"] in ("web_fetch", "browser_open") and
                                  re.search(r"https?://\S+", last_user) else
                                  "print(2+2)" if t["name"] == "run_python" else
                                  (_tick(last_user) or ("print(2+2)" if t["name"] == "sandbox_python" else "uname -a"))
                                  if t["name"] in ("sandbox_run", "sandbox_python") else last_user[:200])} if props else {}
                return Reply(tool_calls=[{"id": "sim_" + uuid.uuid4().hex[:8], "name": t["name"], "arguments": arg}],
                             input_tokens=P.est_tokens(system + last_user), output_tokens=12)
    if "reply with exactly PASS" in system and "Draft answer:" in last_user:
        draft = last_user.split("Draft answer:", 1)[1].strip()
        text = "PASS" if len(draft) > 20 and not draft.lower().startswith("error") else "The draft is too short or failed; answer the task fully."
        return Reply(text=text, input_tokens=P.est_tokens(system + last_user), output_tokens=P.est_tokens(text))
    if used and tool_msgs:
        text = f"[simulated] Based on {tool_msgs[-1].get('name', 'the tool')}: {tool_msgs[-1]['content'][:400]}"
    else:
        role = (system.split(".")[0][:120] + ". ") if system else ""
        text = f"[simulated] {role}You said: {last_user[:300]}"
    return Reply(text=text, input_tokens=P.est_tokens(system + "".join(m.get("content") or "" for m in messages)),
                 output_tokens=P.est_tokens(text))


async def chat(person: Person, model: str, system: str, messages: list, tools: list | None = None,
               temperature: float | None = None, max_tokens: int | None = None, task: str = "chat",
               platform: str = "studio") -> Reply:
    """Governed call: FinOps routing, compliance screening, policy, hard budget cap and provider checks first
    (raises governance.Blocked), metered after."""
    from .. import compliance, finops
    model, routed_from = finops.route(person.company_id, model, task)
    try:
        messages = compliance.screen(person, None, messages, platform, model, system)
    except compliance.ComplianceBlocked as e:
        raise G.Blocked(400, "compliance_blocked", e.message)
    mp = G.admit(person, model)
    t0 = time.monotonic()
    fn = {"anthropic": _anthropic, "simulated": _simulated}.get(mp.provider, _openai)
    try:
        r = await fn(mp, system, messages, tools or [], temperature, max_tokens)
    except Exception as e:
        G.record(person, None, model, mp.provider, task, 0, 0, int((time.monotonic() - t0) * 1000), platform,
                 status="error", error=f"{type(e).__name__}: {e}")
        raise
    r.ms = int((time.monotonic() - t0) * 1000)
    r.model = model
    r.cost = G.record(person, None, model, mp.provider, task, r.input_tokens, r.output_tokens, r.ms, platform,
                      bytes_in=len(json.dumps(messages)), bytes_out=len(r.text), routed_from=routed_from)
    return r


def model_label(model: str) -> str:
    return model


def is_simulated(model: str) -> bool:
    return model.startswith("kestrel-sim")


def default_model() -> str:
    return G.pick_model(None)


def architect_model() -> str:
    return G.pick_model(S.get("architect_model"), "architect_model")
