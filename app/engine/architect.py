"""Architect: the swarm agent you talk to when you don't know what to build yet. It asks, suggests, and when you
are ready it returns a build spec (agent, workflow or app) the Studio turns into a draft. It also writes the
single-file web apps that 'app' builds serve."""
from __future__ import annotations

import json
import re

from ..models import Person
from . import llm
from .runner import TEMPLATES

SPEC_RE = re.compile(r"```(?:json|kestrel-spec)?\s*(\{.*?\"kind\".*?\})\s*```", re.S)
TOOLS = ["web_search", "web_fetch", "knowledge", "http", "python", "sub_agent"]

SYSTEM = f"""You are Architect, the build guide inside Kestrel, a company's AI platform. People come to you to decide
what to build with AI and to get it built. Kestrel can build three kinds of things:
- agent: one model with instructions and tools ({', '.join(TOOLS)}), callable from chat, Slack, Teams, API, apps or a schedule
- workflow: several agents wired together (templates: {', '.join(f'{k} = {v}' for k, v in TEMPLATES.items())})
- app: a single-page web app people open in the browser; it can call one agent with kestrel.ask(text)

How to help:
1. If the idea is vague, ask at most two short questions (who uses it, what goes in, what comes out).
2. Suggest the simplest thing that works; prefer an agent over a workflow, a workflow over an app.
3. When the person is ready (or the request is already clear), reply with one or two sentences and then a JSON block:
```kestrel-spec
{{"kind": "agent|workflow|app", "name": "Short name", "description": "One sentence: what it does and for whom",
  "instructions": "The system prompt for the main model", "tools": ["web_search"], "template": "blank|react|rag|planexec|debate|triage|supervisor",
  "app_prompt": "For apps only: what the page should show and do"}}
```
Use only the tools listed. Keep names under 40 characters. Never invent existing builds; Kestrel checks duplicates itself."""


def parse_spec(text: str) -> dict | None:
    m = SPEC_RE.search(text or "")
    if not m:
        return None
    try:
        s = json.loads(m.group(1))
    except ValueError:
        return None
    if s.get("kind") not in ("agent", "workflow", "app") or not s.get("name"):
        return None
    s["tools"] = [t for t in s.get("tools") or [] if t in TOOLS]
    s["template"] = s.get("template") if s.get("template") in TEMPLATES else ("react" if s["kind"] == "workflow" else "blank")
    s["name"] = str(s["name"])[:80]
    return s


def strip_spec(text: str) -> str:
    return SPEC_RE.sub("", text or "").strip()


def rule_spec(text: str) -> dict:
    """Spec without a model (simulated provider): keyword reading of the request."""
    low = text.lower()
    kind = "app" if re.search(r"\b(app|page|dashboard|calculator|form|portal|website|tracker)\b", low) else \
        "workflow" if re.search(r"\b(then|pipeline|workflow|route|triage|steps|review)\b", low) else "agent"
    tools = [t for t, words in (("web_search", ("search", "web", "news", "latest", "research")),
                                ("knowledge", ("policy", "docs", "document", "handbook", "manual", "faq")),
                                ("http", ("api", "crm", "system", "endpoint")),
                                ("python", ("calculate", "compute", "analy", "forecast", "csv")))
             if any(w in low for w in words)]
    words = [w for w in re.findall(r"[A-Za-z]+", text) if len(w) > 3 and w.lower() not in
             ("build", "make", "create", "that", "which", "would", "want", "with", "agent", "please", "something")][:4]
    name = (" ".join(words).title() or "New build")[:40]
    template = "triage" if "triage" in low or "route" in low else "planexec" if kind == "workflow" else "blank"
    return {"kind": kind, "name": name, "description": text.strip()[:240], "tools": tools, "template": template,
            "instructions": f"You help with this job: {text.strip()[:400]}. Be accurate, concise and say when you are unsure.",
            "app_prompt": text.strip()[:600] if kind == "app" else ""}


async def propose(person: Person, history: list, text: str, model: str) -> tuple[str, dict | None, llm.Reply | None]:
    if llm.is_simulated(model):
        build_words = re.search(r"\b(build|make|create|need|want|automate)\b", text.lower())
        if not build_words:
            return ("Tell me the job you want done: who it's for, what goes in, and what should come out. "
                    "For example: \"an agent that answers HR policy questions from our handbook\"."), None, None
        spec = rule_spec(text)
        return (f"Here's a starting point: a{'n' if spec['kind'][0] in 'aeiou' else ''} {spec['kind']} called "
                f"\"{spec['name']}\". Create the draft and refine it in the Studio."), spec, None
    msgs = history[-12:] + [{"role": "user", "content": text}]
    r = await llm.chat(person, model, SYSTEM, msgs, task="analysis")
    return strip_spec(r.text) or "Here's a spec you can create:", parse_spec(r.text), r


APP_SYSTEM = """You write one self-contained HTML file for a small web app. Rules:
- Output ONLY the HTML document, starting with <!DOCTYPE html>. No commentary, no Markdown fences.
- All CSS and JavaScript inline. You may load libraries from https://cdn.jsdelivr.net only if truly needed.
- Clean, modern, accessible design: system font stack, generous spacing, works on phones.
- Store user data in memory (variables); localStorage may be unavailable.
- If the app needs AI, call: const answer = await kestrel.ask("prompt text"); it returns a string. Show a loading state.
- No external network calls except kestrel.ask and the CDN."""


def sim_app(name: str, prompt: str) -> str:
    esc = lambda s: (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(name)}</title><style>body{{font:15px/1.6 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:720px;margin:40px auto;padding:0 18px;color:#262626}}
h1{{font-size:24px;margin:0 0 4px}}p.s{{color:#6e6e6e;margin:0 0 22px}}textarea{{width:100%;min-height:90px;padding:10px;border:1px solid #e6e6e3;border-radius:8px;font:inherit}}
button{{margin-top:10px;padding:8px 16px;border:1px solid #e2c58c;background:#f7e9cc;color:#7a520a;border-radius:6px;font-weight:600;cursor:pointer}}
#out{{white-space:pre-wrap;margin-top:18px;padding:14px;border-radius:8px;background:#f6f6f4;min-height:40px}}</style></head>
<body><h1>{esc(name)}</h1><p class="s">{esc(prompt)}</p><textarea id="q" placeholder="Type here…"></textarea><br>
<button id="go">Ask</button><div id="out"></div>
<script>document.getElementById('go').onclick=async()=>{{const o=document.getElementById('out');o.textContent='Thinking…';
try{{o.textContent=await kestrel.ask(document.getElementById('q').value)}}catch(e){{o.textContent='Error: '+e.message}}}};</script></body></html>"""


async def generate_app(person: Person, name: str, prompt: str, model: str, current_html: str = "") -> tuple[str, llm.Reply | None]:
    if llm.is_simulated(model):
        return sim_app(name, prompt), None
    user = f"App name: {name}\nWhat it should do: {prompt}"
    if current_html:
        user += f"\n\nHere is the current version; change it as asked and return the full file:\n{current_html[:60000]}"
    r = await llm.chat(person, model, APP_SYSTEM, [{"role": "user", "content": user}], max_tokens=16000, task="coding")
    html = r.text.strip()
    html = re.sub(r"^```(?:html)?\s*|\s*```$", "", html)
    if "<html" not in html.lower():
        raise ValueError("The model did not return an HTML page; try again or rephrase")
    return html, r
