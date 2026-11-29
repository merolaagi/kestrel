"""Shadow AI discovery: find AI tools people use outside the sanctioned ones, from DNS or proxy logs.

Kestrel cannot see your network by itself. Feed it logs, either uploaded or pushed by a shipper with an ingest
token: Pi-hole / dnsmasq query logs, AdGuard, Zscaler or Squid style proxy lines, or simple CSV/JSON lines with a
timestamp, a client (email, hostname or IP) and a domain. Lines that don't match a known AI service are ignored
and never stored."""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from .models import Person, ShadowHit

# domain suffix -> tool name
AI_DOMAINS = {
    "chatgpt.com": "ChatGPT", "chat.openai.com": "ChatGPT", "openai.com": "OpenAI", "oaiusercontent.com": "ChatGPT",
    "claude.ai": "Claude", "anthropic.com": "Anthropic", "gemini.google.com": "Gemini", "aistudio.google.com": "Google AI Studio",
    "notebooklm.google.com": "NotebookLM", "bard.google.com": "Gemini", "copilot.microsoft.com": "Microsoft Copilot",
    "githubcopilot.com": "GitHub Copilot", "copilot-proxy.githubusercontent.com": "GitHub Copilot",
    "perplexity.ai": "Perplexity", "poe.com": "Poe", "character.ai": "Character.AI", "meta.ai": "Meta AI",
    "grok.com": "Grok", "x.ai": "xAI", "deepseek.com": "DeepSeek", "chat.deepseek.com": "DeepSeek", "mistral.ai": "Mistral",
    "chat.mistral.ai": "Mistral Le Chat", "groq.com": "Groq", "cohere.com": "Cohere", "huggingface.co": "Hugging Face",
    "openrouter.ai": "OpenRouter", "together.ai": "Together AI", "fireworks.ai": "Fireworks", "replicate.com": "Replicate",
    "cursor.com": "Cursor", "cursor.sh": "Cursor", "codeium.com": "Codeium", "windsurf.com": "Windsurf", "tabnine.com": "Tabnine",
    "replit.com": "Replit", "v0.dev": "v0", "lovable.dev": "Lovable", "bolt.new": "Bolt", "phind.com": "Phind", "you.com": "You.com",
    "pi.ai": "Pi", "jasper.ai": "Jasper", "writesonic.com": "Writesonic", "copy.ai": "Copy.ai", "quillbot.com": "QuillBot",
    "wordtune.com": "Wordtune", "grammarly.com": "Grammarly", "midjourney.com": "Midjourney", "leonardo.ai": "Leonardo",
    "ideogram.ai": "Ideogram", "stability.ai": "Stability AI", "runwayml.com": "Runway", "pika.art": "Pika",
    "elevenlabs.io": "ElevenLabs", "suno.com": "Suno", "udio.com": "Udio", "otter.ai": "Otter", "fireflies.ai": "Fireflies",
    "gamma.app": "Gamma", "tome.app": "Tome", "beautiful.ai": "Beautiful.ai", "kimi.moonshot.cn": "Kimi",
    "qianwen.aliyun.com": "Qwen", "manus.im": "Manus", "genspark.ai": "Genspark",
}
_SORTED = sorted(AI_DOMAINS, key=len, reverse=True)
DOMAIN_RE = re.compile(r"(?i)\b((?:[a-z0-9-]+\.)+[a-z]{2,})\b")
PIHOLE = re.compile(r"(?i)^(\w{3}\s+\d+\s+[\d:]+).*?query\[\w+\]\s+(\S+)\s+from\s+(\S+)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def tool_for(domain: str) -> str | None:
    d = domain.lower().strip(".")
    for suf in _SORTED:
        if d == suf or d.endswith("." + suf):
            return AI_DOMAINS[suf]
    return None


def _day(text: str | None, fallback: datetime) -> str:
    if text:
        t = str(text).strip()
        try:
            if t.replace(".", "").isdigit():
                return datetime.fromtimestamp(float(t), timezone.utc).strftime("%Y-%m-%d")
            return datetime.fromisoformat(t.replace("Z", "+00:00")[:25]).strftime("%Y-%m-%d")
        except ValueError:
            try:
                return datetime.strptime(f"{fallback.year} {t[:15]}", "%Y %b %d %H:%M:%S").strftime("%Y-%m-%d")
            except ValueError:
                pass
    return fallback.strftime("%Y-%m-%d")


def parse(text: str, now: datetime) -> list[tuple[str, str, str]]:
    """(day, domain, client) for each line that names a known AI domain."""
    out = []
    lines = text.splitlines()
    head = lines[0].lower() if lines else ""
    if head.startswith("{"):
        for ln in lines:
            try:
                j = json.loads(ln)
            except ValueError:
                continue
            dom = str(j.get("domain") or j.get("host") or j.get("query") or j.get("url") or "")
            m = DOMAIN_RE.search(dom)
            if m and tool_for(m.group(1)):
                out.append((_day(j.get("ts") or j.get("time") or j.get("timestamp"), now), m.group(1).lower(),
                            str(j.get("client") or j.get("user") or j.get("src") or j.get("ip") or "unknown")[:200]))
        return out
    if "," in head and any(h in head for h in ("domain", "host", "url")):
        rd = csv.DictReader(io.StringIO(text))
        for r in rd:
            r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
            dom = r.get("domain") or r.get("host") or r.get("hostname") or r.get("url") or ""
            m = DOMAIN_RE.search(dom)
            if m and tool_for(m.group(1)):
                client = r.get("user") or r.get("email") or r.get("client") or r.get("src_ip") or r.get("ip") or r.get("device") or "unknown"
                out.append((_day(r.get("timestamp") or r.get("time") or r.get("date") or r.get("ts"), now), m.group(1).lower(), client[:200]))
        return out
    for ln in lines:
        m = PIHOLE.search(ln)
        if m:
            if tool_for(m.group(2)):
                out.append((_day(m.group(1), now), m.group(2).lower(), m.group(3)[:200]))
            continue
        doms = [d for d in DOMAIN_RE.findall(ln) if tool_for(d)]
        if doms:
            em = EMAIL.search(ln)
            ip = re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", ln)
            ts = re.match(r"^\s*([\d.]{10,}|\d{4}-\d\d-\d\dT?[\d:]*)", ln)
            out.append((_day(ts.group(1) if ts else None, now), doms[0].lower(), (em.group(0) if em else ip.group(0) if ip else "unknown")))
    return out


def ingest(db: DB, company_id: int, text: str, source: str, now: datetime) -> dict:
    rows = parse(text, now)
    people = {p.email.lower(): p.id for p in db.scalars(select(Person).where(Person.company_id == company_id))}
    agg: dict = {}
    for day, dom, client in rows:
        k = (day, dom, client.lower())
        agg[k] = agg.get(k, 0) + 1
    for (day, dom, client), n in agg.items():
        h = db.scalar(select(ShadowHit).where(ShadowHit.company_id == company_id, ShadowHit.day == day,
                                              ShadowHit.domain == dom, ShadowHit.client == client))
        if h is None:
            db.add(ShadowHit(company_id=company_id, day=day, domain=dom, tool=tool_for(dom) or dom, client=client,
                             person_id=people.get(client), hits=n, source=source))
        else:
            h.hits += n
    db.commit()
    return {"lines_matched": len(rows), "groups": len(agg), "tools": sorted({tool_for(d) for _, d, _ in rows})}


def summary(db: DB, company_id: int, since_day: str) -> list[dict]:
    q = select(ShadowHit.tool, func.sum(ShadowHit.hits), func.count(func.distinct(ShadowHit.client)),
               func.min(ShadowHit.day), func.max(ShadowHit.day)).where(
        ShadowHit.company_id == company_id, ShadowHit.day >= since_day).group_by(ShadowHit.tool)
    return [{"tool": t, "hits": int(h or 0), "clients": int(c or 0), "first": a, "last": b}
            for t, h, c, a, b in db.execute(q)]
