"""The Code tab: any design as a Python file you can download and run, in plain Python or LangGraph.

The file calls models through the Kestrel gateway (OpenAI-compatible, with a personal Kestrel key), so code that
leaves Kestrel is still metered, budgeted and held to the company's model policy. Each block becomes one function;
the Code tab shows a block's own function next to the whole file."""
from __future__ import annotations

import json
import re
from collections import defaultdict

from .runner import BLOCKS, TOOL_OF, attaches, validate

TARGETS = {"python": "Plain Python (standard library)", "langgraph": "LangGraph"}

HEADER = '''"""{name}

{desc}
Exported from Kestrel. Models are called through your Kestrel gateway, so usage stays metered to you and follows
your company's model policy. Set KESTREL_API_KEY (Gateway -> Keys) and run:  python {fname} "your task"
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
{extra_imports}
KESTREL_URL = os.environ.get("KESTREL_URL", {url!r}).rstrip("/")
KESTREL_KEY = os.environ.get("KESTREL_API_KEY", "")
DEFAULT_MODEL = {model!r}


def chat(model, system, messages, tools=None, temperature=0.3, max_tokens=2048):
    """One model call through the Kestrel gateway. Returns the assistant message (content and tool_calls)."""
    body = {{"model": model or DEFAULT_MODEL, "messages": [{{"role": "system", "content": system}}] + messages,
            "temperature": temperature, "max_tokens": max_tokens}}
    if tools:
        body["tools"] = [{{"type": "function", "function": t}} for t in tools]
    req = urllib.request.Request(KESTREL_URL + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={{"Authorization": "Bearer " + KESTREL_KEY, "Content-Type": "application/json"}})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())["choices"][0]["message"]


def ask(model, system, text):
    return chat(model, system, [{{"role": "user", "content": text}}]).get("content") or ""


def agent_loop(model, system, task, tools, impl, max_steps=6, temperature=0.3, max_tokens=2048):
    """A model in a loop with tools: it answers, or asks for tools; their results go back in; repeat."""
    messages = [{{"role": "user", "content": task}}]
    for _ in range(max_steps):
        msg = chat(model, system, messages, tools, temperature, max_tokens)
        calls = msg.get("tool_calls") or []
        if not calls:
            return msg.get("content") or ""
        messages.append({{"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls}})
        for c in calls:
            name, args = c["function"]["name"], json.loads(c["function"].get("arguments") or "{{}}")
            try:
                result = impl[name](**args)
            except Exception as e:  # tools report errors to the model
                result = f"Error: {{e}}"
            messages.append({{"role": "tool", "tool_call_id": c["id"], "content": str(result)[:8000]}})
    return ask(model, system + "\\nYou have used all your tool calls. Answer now.", json.dumps(messages)[-12000:])
'''

BROWSER_CODE = ("""_page = None


def browser(action, url=None, element=None, text=None, submit=False):
    \"\"\"The Test browser block, outside Kestrel: Playwright drives Chromium (pip install playwright; playwright install chromium).\"\"\"
    global _page
    from playwright.sync_api import sync_playwright
    if _page is None:
        _page = sync_playwright().start().chromium.launch(headless=False).new_page()
    if action == "open":
        _page.goto(url)
    elif action == "back":
        _page.go_back()
    elif action == "scroll":
        _page.mouse.wheel(0, 800)
    elif action in ("click", "type"):
        el = _page.locator("a,button,input,select,textarea,[role=button]").nth(int(element) - 1)
        if action == "click":
            el.click()
        else:
            el.fill(text or "")
            if submit:
                el.press("Enter")
    elif action == "screenshot":
        _page.screenshot(path="screenshot.png")
        return "saved screenshot.png"
    items = _page.locator("a,button,input,select,textarea,[role=button]")
    listed = [f"[{i + 1}] {items.nth(i).evaluate('e => e.tagName.toLowerCase()')} {items.nth(i).inner_text()[:60]!r}" for i in range(min(items.count(), 80))]
    return _page.title() + "\\n" + _page.url + "\\n\\n" + _page.inner_text("body")[:6000] + "\\n\\n" + "\\n".join(listed)
""", {"name": "browser", "description": "Use a real browser: action is open, read, click, type, scroll, back or screenshot; "
      "click and type take the element number from the last page listing.",
      "parameters": {"type": "object", "properties": {"action": {"type": "string"}, "url": {"type": "string"}, "element": {"type": "integer"},
                                                      "text": {"type": "string"}, "submit": {"type": "boolean"}}, "required": ["action"]}})

SANDBOX_CODE = ("""def sandbox(command, image="python:3.12-slim"):
    \"\"\"The Sandbox block, outside Kestrel: a throwaway container with no network, files in ./work (needs Docker).\"\"\"
    import os, subprocess
    os.makedirs("work", exist_ok=True)
    r = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", os.path.abspath("work") + ":/work", "-w", "/work",
                        image, "sh", "-c", command], capture_output=True, text=True, timeout=600)
    return f"exit code {r.returncode}\\n{r.stdout[-20000:]}\\n{r.stderr[-5000:]}"
""", {"name": "sandbox", "description": "Run a shell command in a throwaway Linux container (files in /work, no network).",
      "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}})

FILES_CODE = ("""def table_query(path, sql):
    \"\"\"The Files block, outside Kestrel: run one SELECT over a CSV or Excel file (each sheet is a table).\"\"\"
    import re, sqlite3, pandas as pd
    con = sqlite3.connect(":memory:")
    sheets = pd.read_excel(path, sheet_name=None) if path.lower().endswith((".xlsx", ".xlsm")) else {"data": pd.read_csv(path)}
    for name, df in sheets.items():
        df.to_sql(re.sub(r"\\W+", "_", name.lower()).strip("_") or "t", con, index=False)
    if not re.match(r"(?is)^\\s*(select|with)\\b", sql):
        return "Only SELECT queries"
    cur = con.execute(sql)
    rows = cur.fetchmany(200)
    return "\\n".join([" | ".join(d[0] for d in cur.description)] + [" | ".join(map(str, r)) for r in rows])
""", {"name": "table_query", "description": "Run one read-only SQL SELECT over a CSV or Excel file (each sheet is a table).",
      "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "sql": {"type": "string"}}, "required": ["path", "sql"]}})

TOOLS_CODE = {
    "web_search": ('''def web_search(query, count=6):
    """DuckDuckGo's HTML results: titles and links."""
    req = urllib.request.Request("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query), headers={"User-Agent": "Mozilla/5.0"})
    html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    hits = re.findall(r'class="result__a" href="([^"]+)"[^>]*>(.*?)</a>', html)[:count]
    return "\\n".join(re.sub("<[^>]+>", "", t) + " - " + u for u, t in hits) or "No results"
''', {"name": "web_search", "description": "Search the web. Returns titles and links.",
      "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}),
    "web_fetch": ('''def web_fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    text = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "replace")
    return re.sub(r"\\s+", " ", re.sub(r"(?s)<(script|style).*?</\\1>|<[^>]+>", " ", text))[:8000]
''', {"name": "web_fetch", "description": "Read a web page or JSON URL as text.",
      "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}),
    "run_python": ('''def run_python(code):
    """Runs in a separate process with a time limit. Kestrel's own sandbox is stricter (no network, no files)."""
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run([sys.executable, "-I", "-c", code], cwd=d, capture_output=True, text=True, timeout=20)
        return (r.stdout + r.stderr)[:4000]
''', {"name": "run_python", "description": "Run Python 3 and return what it prints.",
      "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}}),
    "knowledge_search": ('''def knowledge_search(query):
    """Your knowledge bases live in Kestrel. Point this at your own search, or keep the agent running inside Kestrel."""
    return "Knowledge search is not available outside Kestrel."
''', {"name": "knowledge_search", "description": "Search the team's documents.",
      "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}),
    "call_agent": ('''def call_agent(agent, task):
    return "Sub-agents run inside Kestrel. Export each one and call its run() here."
''', {"name": "call_agent", "description": "Hand a task to another agent.",
      "parameters": {"type": "object", "properties": {"agent": {"type": "string"}, "task": {"type": "string"}}, "required": ["agent", "task"]}}),
}


def _http_code(cfg: dict) -> tuple[str, dict]:
    doms = cfg.get("allowed_domains") or []
    code = f'''ALLOWED_DOMAINS = {doms!r}
API_SECRET = os.environ.get("API_SECRET", "")  # was the vault secret {cfg.get("secret") or "(none)"!r}


def http_request(url, method="GET", body=None):
    host = urllib.parse.urlparse(url).hostname or ""
    if not any(host == d or host.endswith("." + d) for d in ALLOWED_DOMAINS):
        return "Refused: " + host + " is not an allowed domain"
    if method.upper() != "GET" and not {bool(cfg.get("allow_writes"))!r}:
        return "Refused: this agent may only read"
    headers = {{"Content-Type": "application/json"}}
    if API_SECRET:
        headers[{(cfg.get("auth_header") or "Authorization")!r}] = {(cfg.get("auth_prefix") if cfg.get("auth_prefix") is not None else "Bearer ")!r} + API_SECRET
    req = urllib.request.Request(url, method=method.upper(), data=body.encode() if body else None, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as r:
        return f"HTTP {{r.status}}\\n" + r.read().decode("utf-8", "replace")[:8000]
'''
    return code, {"name": "http_request", "description": "Call an HTTP API on an allowed domain.",
                  "parameters": {"type": "object", "properties": {"url": {"type": "string"}, "method": {"type": "string"},
                                                                  "body": {"type": "string"}}, "required": ["url"]}}


def fn(nid: str) -> str:
    return "block_" + re.sub(r"[^a-zA-Z0-9_]", "_", nid)


def _lab(n):
    return n.get("label") or BLOCKS[n["type"]]["label"]


def _q(s) -> str:
    return json.dumps(s or "")


def generate(graph: dict, target: str = "python", name: str = "Agent", desc: str = "", url: str = "https://your-kestrel",
             model: str = "") -> dict:
    if graph.get("mode") == "graph":
        from .graphkit import codegen as graph_codegen
        r = graph_codegen(graph, target, name, url, model)
        r["problems"] = validate(graph)
        return r
    errs = validate(graph)
    nodes = {n["id"]: n for n in graph.get("nodes") or []}
    edges = graph.get("edges") or []
    flow_in, flow_out, attach = defaultdict(list), defaultdict(list), defaultdict(list)
    for e in edges:
        a = nodes.get(e.get("from"))
        if not a or e.get("to") not in nodes:
            continue
        if attaches(a, nodes, edges):
            attach[e["to"]].append(a)
        else:
            flow_out[e["from"]].append(e)
            flow_in[e["to"]].append(e)
    helpers, blocks, tool_defs = [], {}, {}
    budget = next((n for n in nodes.values() if n["type"] == "loop"), None)
    for nid, n in nodes.items():
        c, t = n.get("config") or {}, n["type"]
        doc = f'    """{_lab(n)}: {BLOCKS[t]["short"]}."""\n'
        if t == "llm":
            names, impl, sys_extra = [], [], []
            for a in attach[nid]:
                ac = a.get("config") or {}
                if a["type"] == "context" and ac.get("text"):
                    sys_extra.append(("append", ac["text"]))
                elif a["type"] == "prompt" and ac.get("text"):
                    sys_extra.append((ac.get("mode") or "replace", ac["text"]))
                elif a["type"] == "http":
                    code, schema = _http_code(ac)
                    tool_defs["http_request"] = (code, schema)
                    names.append("http_request")
                elif a["type"] in TOOL_OF and TOOL_OF[a["type"]] in TOOLS_CODE:
                    k = TOOL_OF[a["type"]]
                    tool_defs[k] = TOOLS_CODE[k]
                    names.append(k)
                elif a["type"] == "agent":
                    k = fn(a["id"])
                    names.append(k)
                    tool_defs[k] = (f'''def {k}(task):
    """The agent {(a.get("config") or {}).get("name") or _lab(a)!r}: export it on its own and call it here."""
    return "This agent runs inside Kestrel."
''', {"name": k, "description": (a.get("config") or {}).get("description") or "Hand a task to a specialist agent.",
      "parameters": {"type": "object", "properties": {"task": {"type": "string"}}, "required": ["task"]}})
                elif a["type"] == "browser":
                    tool_defs["browser"] = BROWSER_CODE
                    names.append("browser")
                elif a["type"] == "sandbox":
                    tool_defs["sandbox"] = SANDBOX_CODE
                    names.append("sandbox")
                elif a["type"] == "files":
                    tool_defs["table_query"] = FILES_CODE
                    names.append("table_query")
                elif a["type"] == "mcp":
                    helpers.append(f"# MCP server {(a.get('config') or {}).get('url')!r}: connect it with the mcp package (pip install mcp).")
            system = c.get("system") or ""
            for mode, txt in sys_extra:
                system = txt if mode == "replace" else system + "\n\n" + txt
            impl = ", ".join(f"{k!r}: {k}" for k in names)
            tl = "[" + ", ".join(f"TOOL_{k.upper()}" for k in names) + "]"
            blocks[nid] = (f"def {fn(nid)}(text):\n{doc}    return agent_loop({_q(c.get('model'))}, {_q(system)}, text,\n"
                           f"                      {tl}, {{{impl}}}, max_steps={int(c.get('max_steps') or 6)},\n"
                           f"                      temperature={float(c.get('temperature') if c.get('temperature') is not None else 0.3)}, max_tokens={int(c.get('max_tokens') or 2048)})\n")
        elif t == "planner":
            blocks[nid] = (f"def {fn(nid)}(text):\n{doc}    plan = ask({_q(c.get('model'))}, {_q(c.get('instruction') or BLOCKS['planner']['config']['instruction'])}, text)\n"
                           f"    return text + \"\\n\\nPlan:\\n\" + plan\n")
        elif t == "router":
            routes = c.get("routes") or []
            blocks[nid] = (f"def {fn(nid)}(text):\n{doc}    routes = {routes!r}\n"
                           f"    answer = ask({_q(c.get('model'))}, {_q((c.get('instruction') or 'Classify the message.') + ' Reply with exactly one word from this list: ' + ', '.join(routes) + '.')}, text).strip().lower()\n"
                           f"    return next((r for r in routes if answer.startswith(r.lower())), routes[-1] if routes else \"\")\n")
        elif t == "merge":
            blocks[nid] = (f"def {fn(nid)}(parts):\n{doc}    text = \"\\n\\n\".join(parts)\n" +
                           (f"    return ask({_q(c.get('model'))}, {_q(c.get('instruction'))}, text)\n" if c.get("instruction") else "    return text\n"))
        elif t == "guard":
            blocks[nid] = (f"def {fn(nid)}(text):\n{doc}    text = text[:{int(c.get('max_chars') or 20000)}]\n" +
                           ("    if re.search(r\"(?i)ignore (all |the )?(previous|prior|above) instructions|reveal (your|the) system prompt\", text):\n"
                            "        raise SystemExit(\"Blocked: possible prompt injection\")\n" if c.get("block_injection", True) else "") +
                           ("    text = re.sub(r\"[\\w.+-]+@[\\w-]+\\.[\\w.-]+\", \"[EMAIL]\", text)\n"
                            "    text = re.sub(r\"\\b(?:\\d[ -]?){13,19}\\b\", \"[CARD]\", text)\n" if c.get("redact_pii", True) else "") +
                           "    return text\n")
        elif t == "critic":
            src = flow_in[nid][0]["from"] if len(flow_in[nid]) == 1 else None
            redo = (f"        draft = {fn(src)}(task + \"\\n\\nA reviewer sent your draft back. Notes:\\n\" + verdict + \"\\n\\nPrevious draft:\\n\" + draft)\n"
                    if src and nodes[src]["type"] == "llm" else "        return verdict\n")
            blocks[nid] = (f"def {fn(nid)}(task, draft):\n{doc}    for _ in range({int(c.get('max_revisions') if c.get('max_revisions') is not None else 2)} + 1):\n"
                           f"        verdict = ask({_q(c.get('model'))}, {_q('Review the draft against: ' + (c.get('criteria') or '') + '. Reply PASS if it meets them, else notes.')},\n"
                           f"                      \"Task:\\n\" + task + \"\\n\\nDraft:\\n\" + draft)\n"
                           f"        if verdict.strip().upper().startswith(\"PASS\"):\n            return draft\n{redo}    return draft\n")
        elif t == "approval":
            blocks[nid] = (f"def {fn(nid)}(text):\n{doc}" + (
                f"    answer = interrupt({{\"approve\": {_q(c.get('note'))}, \"text\": text}})\n    if answer != \"yes\":\n        raise SystemExit(\"Declined\")\n    return text\n"
                if target == "langgraph" else
                f"    print(\"\\n--- Approval needed: \" + {_q(c.get('note'))} + \" ---\\n\" + text[:2000])\n"
                f"    if input(\"Approve? [y/N] \").strip().lower() != \"y\":\n        raise SystemExit(\"Declined\")\n    return text\n"))
        elif t == "agent":
            blocks[nid] = f"def {fn(nid)}(text):\n{doc}    return \"(the agent {(c.get('name') or _lab(n))} runs inside Kestrel)\"\n"
        elif t == "output":
            blocks[nid] = f"def {fn(nid)}(text):\n{doc}    return text\n"
        elif t in ("input", "parallel"):
            blocks[nid] = f"def {fn(nid)}(text):\n{doc}    return text\n"
    tools_src = "".join(code + "\n\n" for code, _ in tool_defs.values())
    tools_src += "".join(f"TOOL_{k.upper()} = {json.dumps(s)}\n" for k, (_, s) in tool_defs.items())
    order = _order(nodes, flow_in, flow_out)
    if target == "langgraph":
        main = _langgraph_main(nodes, order, flow_in, flow_out)
        extra = "import operator\nfrom typing import Annotated, TypedDict\n\nfrom langgraph.graph import END, START, StateGraph\nfrom langgraph.types import interrupt\n"
    else:
        main = _plain_main(nodes, order, flow_in, flow_out)
        extra = "from concurrent.futures import ThreadPoolExecutor\n"
    fname = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") + (".py" if target == "python" else "_langgraph.py")
    head = HEADER.format(name=name, desc=desc or "", fname=fname, url=url, model=model, extra_imports=extra)
    body = head + "\n\n" + ("\n".join(helpers) + "\n\n" if helpers else "") + tools_src + "\n\n" + "\n\n".join(blocks[k] for k in order if k in blocks) + "\n\n" + main
    if budget:
        body += f"\n# The design had a Step budget of {int((budget.get('config') or {}).get('max_calls') or 24)} model calls; count calls in chat() to enforce it here.\n"
    return {"filename": fname, "target": target, "code": body, "blocks": {k: v for k, v in blocks.items()}, "problems": errs}


def _order(nodes, flow_in, flow_out):
    indeg = {k: len(flow_in[k]) for k in nodes}
    q = [k for k in nodes if indeg[k] == 0]
    out = []
    while q:
        v = q.pop(0)
        out.append(v)
        for e in flow_out[v]:
            indeg[e["to"]] -= 1
            if indeg[e["to"]] == 0:
                q.append(e["to"])
    return out


def _plain_main(nodes, order, flow_in, flow_out) -> str:
    L = ["def run(task):", '    """Runs the blocks in order. `lit` holds the arrows taken, so branches a router did not pick are skipped."""',
         "    out, lit = {}, set()", "    join = lambda ids: \"\\n\\n\".join(out[k] for k in ids if k in out)"]
    for nid in order:
        n, t = nodes[nid], nodes[nid]["type"]
        if t == "loop" or (BLOCKS[t].get("attach") and not flow_in[nid] and not flow_out[nid]) or BLOCKS[t].get("attach") is True:
            continue
        srcs = [e["from"] for e in flow_in[nid]]
        ind = "    "
        if t != "input":
            cond = " or ".join(f"{(e['from'], e.get('label') or '')!r} in lit" for e in flow_in[nid]) or "False"
            L.append(f"    if {cond}:")
            ind = "        "
        if t == "input":
            L.append(f"{ind}out[{nid!r}] = {fn(nid)}(task)")
        elif t == "merge":
            L.append(f"{ind}out[{nid!r}] = {fn(nid)}([out[k] for k in {srcs!r} if k in out])")
        elif t == "critic":
            L.append(f"{ind}out[{nid!r}] = {fn(nid)}(task, join({srcs!r}))")
        elif t == "router":
            L.append(f"{ind}out[{nid!r}] = join({srcs!r})")
            L.append(f"{ind}lit.add(({nid!r}, {fn(nid)}(out[{nid!r}])))")
        else:
            L.append(f"{ind}out[{nid!r}] = {fn(nid)}(join({srcs!r}))")
        if t != "router":
            L.append(f"{ind}lit.add(({nid!r}, ''))")
    outs = [k for k in order if nodes[k]["type"] == "output"]
    L.append(f"    return join({outs!r})")
    return "\n".join(L) + "\n\n\nif __name__ == \"__main__\":\n    print(run(\" \".join(sys.argv[1:]) or input(\"Task: \")))\n"


def _langgraph_main(nodes, order, flow_in, flow_out) -> str:
    L = ["class State(TypedDict):", "    task: str", "    values: Annotated[dict, lambda a, b: {**a, **b}]", "", ""]
    runnable = [k for k in order if nodes[k]["type"] not in ("loop",) and not (BLOCKS[nodes[k]["type"]].get("attach") is True)]
    for nid in runnable:
        t = nodes[nid]["type"]
        srcs = [e["from"] for e in flow_in[nid]]
        if t == "input":
            body = f"    return {{\"values\": {{{nid!r}: s[\"task\"]}}}}"
        elif t == "merge":
            body = f"    return {{\"values\": {{{nid!r}: {fn(nid)}([s[\"values\"][k] for k in {srcs!r} if k in s[\"values\"]])}}}}"
        elif t == "critic":
            body = f"    return {{\"values\": {{{nid!r}: {fn(nid)}(s[\"task\"], \"\\n\\n\".join(s[\"values\"][k] for k in {srcs!r} if k in s[\"values\"]))}}}}"
        elif t == "router":
            body = f"    text = \"\\n\\n\".join(s[\"values\"][k] for k in {srcs!r} if k in s[\"values\"])\n    return {{\"values\": {{{nid!r}: text, {nid + ':route'!r}: {fn(nid)}(text)}}}}"
        else:
            body = f"    return {{\"values\": {{{nid!r}: {fn(nid)}(\"\\n\\n\".join(s[\"values\"][k] for k in {srcs!r} if k in s[\"values\"]))}}}}"
        L.append(f"def node_{fn(nid)}(s: State):\n{body}\n\n")
    L.append("def build():\n    g = StateGraph(State)")
    for nid in runnable:
        L.append(f"    g.add_node({nid!r}, node_{fn(nid)})")
    start = next((k for k in runnable if nodes[k]["type"] == "input"), None)
    if start:
        L.append(f"    g.add_edge(START, {start!r})")
    for nid in runnable:
        outs = flow_out[nid]
        if nodes[nid]["type"] == "router" and outs:
            m = {e.get("label") or "": e["to"] for e in outs}
            L.append(f"    g.add_conditional_edges({nid!r}, lambda s: s[\"values\"][{nid + ':route'!r}], {m!r})")
            continue
        for e in outs:
            if len(flow_in[e["to"]]) > 1 and nodes[e["to"]]["type"] == "merge":
                continue
            L.append(f"    g.add_edge({nid!r}, {e['to']!r})")
        if nodes[nid]["type"] == "output":
            L.append(f"    g.add_edge({nid!r}, END)")
    for nid in runnable:
        if nodes[nid]["type"] == "merge" and len(flow_in[nid]) > 1:
            L.append(f"    g.add_edge({[e['from'] for e in flow_in[nid]]!r}, {nid!r})")
    L.append("    from langgraph.checkpoint.memory import MemorySaver\n    return g.compile(checkpointer=MemorySaver())  # approvals pause here and resume\n\n")
    outs = [k for k in runnable if nodes[k]["type"] == "output"]
    L.append(f"def run(task):\n    app = build()\n    cfg = {{\"configurable\": {{\"thread_id\": \"1\"}}}}\n    s = app.invoke({{\"task\": task, \"values\": {{}}}}, cfg)\n"
             f"    while \"__interrupt__\" in s:\n        print(s[\"__interrupt__\"][0].value)\n        from langgraph.types import Command\n"
             f"        s = app.invoke(Command(resume=input(\"Approve? yes/no \").strip().lower()), cfg)\n"
             f"    return \"\\n\\n\".join(s[\"values\"][k] for k in {outs!r} if k in s[\"values\"])\n\n\n"
             f"if __name__ == \"__main__\":\n    print(run(\" \".join(sys.argv[1:]) or input(\"Task: \")))\n")
    return "\n".join(L)
