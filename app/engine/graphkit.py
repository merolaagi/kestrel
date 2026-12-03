"""Graph mode helpers: Safety for state machines, the one-to-one LangGraph export, converting a flow design into
graph mode, and the LangGraph-style ready-made designs."""
from __future__ import annotations

import copy
import json
import re
from collections import defaultdict

from .graphrun import CONFIG_TYPES, DEFAULT_BUDGET, TOOL_TYPES, is_config
from .runner import BLOCKS, CHANGES, TOOL_OF

UNTRUSTED = {"web_search": "web search results", "web_fetch": "web pages", "knowledge": "documents", "mcp": "an MCP server's output", "browser": "pages in the test browser", "sandbox": "output of programs in the sandbox", "files": "files from the Files library", "http": "API responses"}


def _label(n):
    return n.get("label") or BLOCKS[n["type"]]["label"]


def _writes(n):
    c = n.get("config") or {}
    return (n["type"] == "http" and bool(c.get("allow_writes"))) or (n["type"] == "mcp" and c.get("effects", CHANGES) == CHANGES) or (n["type"] == "browser" and c.get("mode", "act") == "act") or (n["type"] == "sandbox" and c.get("network") == "allowlist")


def _parts(graph):
    nodes = {n["id"]: n for n in graph.get("nodes") or []}
    out, cfg = defaultdict(list), defaultdict(list)
    for e in graph.get("edges") or []:
        if e.get("from") in nodes and e.get("to") in nodes:
            (cfg[e["to"]] if is_config(nodes[e["from"]]) else out[e["from"]]).append(e)
    return nodes, out, cfg


def offered(graph) -> dict:
    """llm id -> [(tool node, approval node or None)] : the tools the router after each model dispatches to."""
    nodes, out, _ = _parts(graph)
    res = {}
    for nid, n in nodes.items():
        if n["type"] != "llm":
            continue
        r = next((nodes[e["to"]] for e in out[nid] if nodes[e["to"]]["type"] == "router"), None)
        lst = []
        if r and (r.get("config") or {}).get("mode") != "classify":
            for e in out[r["id"]]:
                t, gate = nodes[e["to"]], None
                if t["type"] == "approval":
                    gate = t
                    t = nodes[out[t["id"]][0]["to"]] if out[t["id"]] else None
                if t is not None and t["type"] in TOOL_TYPES:
                    lst.append((t, gate))
        res[nid] = lst
    return res


def most_calls(graph) -> int:
    loop = next((n for n in graph.get("nodes") or [] if n["type"] == "loop"), None)
    return int((loop.get("config") or {}).get("max_calls") or DEFAULT_BUDGET) if loop else DEFAULT_BUDGET


def analyze(graph: dict) -> dict:
    nodes, out, cfg = _parts(graph)
    find = []

    def add(level, title, detail, ids=()):
        find.append({"level": level, "title": title, "detail": detail, "nodes": list(ids)})
    start = next((n["id"] for n in nodes.values() if n["type"] == "input"), None)
    for lid, lst in offered(graph).items():
        n = nodes[lid]
        writers = [(t, g) for t, g in lst if _writes(t)]
        outside = [t for t, _ in lst if t["type"] in UNTRUSTED]
        for t, g in writers:
            if g is None:
                add("block", f"{_label(t)} can change things and no person approves its calls",
                    f"Wire the router to a Human approval block and that block to {_label(t)}: every call then waits for a person, and a decline goes back to {_label(n)} as the tool's result.",
                    [t["id"], lid])
        if writers and outside:
            add("warn", f"Outside text can steer {_label(n)}, which can act",
                f"{', '.join(UNTRUSTED[t['type']] for t in outside)} come back into the same model that can call {', '.join(_label(t) for t, _ in writers)}. Approval holds the action, but split reading and acting into two models if you can.",
                [lid])
        elif outside:
            add("info", f"{_label(n)} reads outside text", "It may carry instructions. Nothing it can call changes anything, so the risk is a wrong answer, not a wrong action.", [lid])
        if not lst and next((1 for e in out[lid] if nodes[e["to"]]["type"] == "router"), None):
            add("info", f"The router after {_label(n)} offers no tools", "Wire tool blocks out of the router (and each back to the model) for the model to call them.", [lid])
    # reach: is there a path from Input to Output passing no Guard?
    guards = [n for n in nodes.values() if n["type"] == "guard"]
    if start:
        seen, todo = {start}, [start]
        while todo:
            v = todo.pop()
            for e in out[v]:
                w = e["to"]
                if w not in seen:
                    seen.add(w)
                    if nodes[w]["type"] != "guard":
                        todo.append(w)
        around = [n for n in nodes.values() if n["type"] == "output" and n["id"] in seen]
        if guards and around:
            add("warn", "A guardrail can be routed around", f"A path from Input reaches {', '.join(_label(o) for o in around)} without passing a Guard.", [o["id"] for o in around])
        elif not guards:
            add("info", "Nothing screens the input", "Add a Guard after Input to redact personal data and stop prompt injection.", [start])
    loops = [n for n in nodes.values() if n["type"] == "llm" and any(e for e in out.get(n["id"], []))]
    budget = most_calls(graph)
    has_budget = any(n["type"] == "loop" for n in nodes.values())
    add("ok" if has_budget else "info", f"Bounded: at most {budget} model calls per run",
        ("The Step budget caps every loop on the board." if has_budget else f"No Step budget block, so graph mode applies its default of {budget}. Add one to choose.") +
        " Critics also stop at their revision limit, and a run passes at most 200 blocks.", [])
    for nid, n in nodes.items():
        if n["type"] == "critic" and not any((e.get("label") or "") == "revise" for e in out[nid]):
            add("warn", f"{_label(n)} has no revise wire", "Draw a wire labelled revise back to the model that wrote the draft.", [nid])
        if n["type"] == "router" and (n.get("config") or {}).get("mode") == "classify":
            routes = [r.lower() for r in (n.get("config") or {}).get("routes") or []]
            if not any(r in ("other", "else", "default") for r in routes):
                add("info", f"{_label(n)} has no catch-all route", "Odd inputs go down the last route. Add one called 'other'.", [nid])
    order = {"block": 0, "warn": 1, "info": 2, "ok": 3}
    find.sort(key=lambda f: order[f["level"]])
    return {"findings": find, "blocking": sum(1 for f in find if f["level"] == "block"), "most_calls": budget}


# ------------------------------------------------------------------ LangGraph export: the board is the graph
def _q(s):
    return json.dumps(s or "")


def fn(nid):
    return "node_" + re.sub(r"[^a-zA-Z0-9_]", "_", nid)


def codegen(graph: dict, target: str, name: str, url: str, model: str) -> dict:
    from .codegen import BROWSER_CODE, FILES_CODE, HEADER, SANDBOX_CODE, TOOLS_CODE, _http_code
    nodes, out, cfg = _parts(graph)
    tools_by_llm = offered(graph)
    tool_defs, blocks = {}, {}
    tname = {}
    for lid, lst in tools_by_llm.items():
        for t, _ in lst:
            if t["type"] == "http":
                code, schema = _http_code(t.get("config") or {})
                tool_defs["http_request"] = (code, schema)
                tname[t["id"]] = "http_request"
            elif t["type"] == "browser":
                tool_defs["browser"] = BROWSER_CODE
                tname[t["id"]] = "browser"
            elif t["type"] == "sandbox":
                tool_defs["sandbox"] = SANDBOX_CODE
                tname[t["id"]] = "sandbox"
            elif t["type"] == "files":
                tool_defs["table_query"] = FILES_CODE
                tname[t["id"]] = "table_query"
            elif t["type"] in TOOL_OF and TOOL_OF[t["type"]] in TOOLS_CODE:
                tool_defs[TOOL_OF[t["type"]]] = TOOLS_CODE[TOOL_OF[t["type"]]]
                tname[t["id"]] = TOOL_OF[t["type"]]
            else:
                k = "tool_" + re.sub(r"[^a-z0-9_]", "_", t["id"].lower())
                tool_defs[k] = (f'def {k}(task):\n    """{_label(t)}: connect it here (it runs inside Kestrel)."""\n    return "not available outside Kestrel"\n',
                                {"name": k, "description": (t.get("config") or {}).get("description") or _label(t),
                                 "parameters": {"type": "object", "properties": {"task": {"type": "string"}}, "required": ["task"]}})
                tname[t["id"]] = k
    for nid, n in nodes.items():
        c, t = n.get("config") or {}, n["type"]
        doc = f'    """{_label(n)}: {BLOCKS[t]["short"]}."""\n'
        if t == "input":
            body = '    return {"messages": [{"role": "user", "content": s["task"]}], "last_text": s["task"]}\n'
        elif t == "llm":
            system = c.get("system") or ""
            for e in cfg[nid]:
                a = nodes[e["from"]]
                if a["type"] in ("prompt", "context") and (a.get("config") or {}).get("text"):
                    system = a["config"]["text"] if a["type"] == "prompt" and (a["config"].get("mode") or "replace") == "replace" else system + "\n\n" + a["config"]["text"]
            tl = "[" + ", ".join(f"TOOL_{tname[x['id']].upper()}" for x, _ in tools_by_llm.get(nid, [])) + "]"
            body = (f"    msg = chat({_q(c.get('model'))}, {_q(system)}, s[\"messages\"], {tl} or None, {float(c.get('temperature') if c.get('temperature') is not None else 0.3)}, {int(c.get('max_tokens') or 2048)})\n"
                    "    msgs = s[\"messages\"] + [{\"role\": \"assistant\", \"content\": msg.get(\"content\") or \"\", **({\"tool_calls\": msg[\"tool_calls\"]} if msg.get(\"tool_calls\") else {})}]\n"
                    "    return {\"messages\": msgs, \"last_text\": msg.get(\"content\") or s[\"last_text\"], \"calls\": s.get(\"calls\", 0) + 1}\n")
        elif t == "router" and c.get("mode") == "classify":
            routes = c.get("routes") or []
            body = (f"    routes = {routes!r}\n    answer = ask({_q(c.get('model'))}, {_q((c.get('instruction') or 'Classify the message.') + ' Reply with exactly one word from: ' + ', '.join(routes))}, s[\"last_text\"]).strip().lower()\n"
                    f"    return {{\"route\": next((r for r in routes if answer.startswith(r.lower())), routes[-1] if routes else \"\")}}\n")
        elif t == "router":
            impl = ", ".join(f"{tname[x['id']]!r}: {tname[x['id']]}" for lst in tools_by_llm.values() for x, _ in lst)
            body = ("    \"\"\"Runs every tool the model asked for (when approval is wired in front of a tool, the graph pauses first).\"\"\"\n"
                    "    last = s[\"messages\"][-1]\n    calls = last.get(\"tool_calls\") or []\n    msgs = list(s[\"messages\"])\n"
                    f"    impl = {{{impl}}}\n"
                    "    for c in calls:\n        name, args = c[\"function\"][\"name\"], json.loads(c[\"function\"].get(\"arguments\") or \"{}\")\n"
                    "        try:\n            result = impl[name](**args)\n        except Exception as e:\n            result = f\"Error: {e}\"\n"
                    "        msgs.append({\"role\": \"tool\", \"tool_call_id\": c[\"id\"], \"content\": str(result)[:8000]})\n"
                    "    return {\"messages\": msgs}\n")
        elif t == "critic":
            body = (f"    verdict = ask({_q(c.get('model'))}, {_q('Review the draft against: ' + (c.get('criteria') or '') + '. Reply PASS if it meets them, else notes.')}, \"Task:\\n\" + s[\"task\"] + \"\\n\\nDraft:\\n\" + s[\"last_text\"])\n"
                    f"    n = s.get(\"revisions\", 0)\n    if verdict.strip().upper().startswith(\"PASS\") or n >= {int(c.get('max_revisions') if c.get('max_revisions') is not None else 2)}:\n        return {{\"verdict\": \"pass\"}}\n"
                    "    return {\"verdict\": \"revise\", \"revisions\": n + 1, \"messages\": s[\"messages\"] + [{\"role\": \"user\", \"content\": \"Revise. Notes:\\n\" + verdict}]}\n")
        elif t == "planner":
            body = (f"    plan = ask({_q(c.get('model'))}, {_q(c.get('instruction') or BLOCKS['planner']['config']['instruction'])}, s[\"task\"])\n"
                    "    return {\"messages\": s[\"messages\"] + [{\"role\": \"user\", \"content\": \"Plan:\\n\" + plan}]}\n")
        elif t == "guard":
            body = ("    text = s[\"messages\"][-1][\"content\"]\n    if re.search(r\"(?i)ignore (all |the )?(previous|prior|above) instructions\", text):\n        raise SystemExit(\"Blocked: possible prompt injection\")\n"
                    "    text = re.sub(r\"[\\w.+-]+@[\\w-]+\\.[\\w.-]+\", \"[EMAIL]\", text)\n    return {\"messages\": s[\"messages\"][:-1] + [{**s[\"messages\"][-1], \"content\": text}], \"last_text\": text}\n")
        elif t == "approval":
            body = f"    answer = interrupt({{\"approve\": {_q(c.get('note'))}, \"last\": s[\"last_text\"][:2000]}})\n    if answer != \"yes\":\n        raise SystemExit(\"Declined\")\n    return {{}}\n"
        elif t == "output":
            body = "    return {\"answer\": s[\"last_text\"]}\n"
        elif t in TOOL_TYPES:
            body = "    return {}  # the router runs this tool; the node marks where control goes after it\n"
        else:
            body = "    return {}\n"
        if not is_config(n) and t != "loop":
            blocks[nid] = f"def {fn(nid)}(s: State):\n{doc}{body}"
    budget = most_calls(graph)
    L = ["class State(TypedDict, total=False):", "    task: str", "    messages: list", "    last_text: str", "    answer: str", "    route: str",
         "    verdict: str", "    revisions: int", "    calls: int", "", ""]
    L.append(f"BUDGET = {budget}  # model calls per run, from the Step budget\n\n")
    L.append("def build():\n    g = StateGraph(State)")
    runnable = [nid for nid in nodes if nid in blocks]
    for nid in runnable:
        L.append(f"    g.add_node({nid!r}, {fn(nid)})")
    start = next((k for k in runnable if nodes[k]["type"] == "input"), None)
    if start:
        L.append(f"    g.add_edge(START, {start!r})")
    for nid in runnable:
        n, es = nodes[nid], out[nid]
        if n["type"] == "output":
            L.append(f"    g.add_edge({nid!r}, END)")
        elif n["type"] == "router" and (n.get("config") or {}).get("mode") == "classify":
            m = {(e.get("label") or ""): e["to"] for e in es}
            L.append(f"    g.add_conditional_edges({nid!r}, lambda s: s[\"route\"], {m!r})")
        elif n["type"] == "router":
            tool_e = [e for e in es if nodes[e["to"]]["type"] in TOOL_TYPES or nodes[e["to"]]["type"] == "approval"]
            exit_e = [e for e in es if e not in tool_e]
            to_tool = tool_e[0]["to"] if tool_e else (exit_e[0]["to"] if exit_e else None)
            done = exit_e[0]["to"] if exit_e else "END"
            L.append(f"    g.add_conditional_edges({nid!r}, lambda s: \"tools\" if s[\"messages\"][-1].get(\"role\") == \"tool\" and s.get(\"calls\", 0) < BUDGET else \"done\",\n"
                     f"                            {{\"tools\": {to_tool!r}, \"done\": {done if done == 'END' else repr(done)}}})")
        elif n["type"] == "llm":
            r = next((e for e in es), None)
            if r:
                L.append(f"    g.add_edge({nid!r}, {r['to']!r})")
        elif n["type"] == "critic":
            m = {("revise" if (e.get("label") or "") == "revise" else "pass"): e["to"] for e in es}
            L.append(f"    g.add_conditional_edges({nid!r}, lambda s: s[\"verdict\"], {m!r})")
        else:
            for e in es[:1] if n["type"] in TOOL_TYPES else es:
                L.append(f"    g.add_edge({nid!r}, {e['to']!r})")
    L.append("    from langgraph.checkpoint.memory import MemorySaver\n    return g.compile(checkpointer=MemorySaver())\n\n")
    L.append("def run(task):\n    app = build()\n    cfg = {\"configurable\": {\"thread_id\": \"1\"}, \"recursion_limit\": 200}\n    s = app.invoke({\"task\": task, \"messages\": []}, cfg)\n"
             "    while \"__interrupt__\" in s:\n        print(s[\"__interrupt__\"][0].value)\n        from langgraph.types import Command\n"
             "        s = app.invoke(Command(resume=input(\"Approve? yes/no \").strip().lower()), cfg)\n    return s.get(\"answer\", s.get(\"last_text\", \"\"))\n\n\n"
             "if __name__ == \"__main__\":\n    print(run(\" \".join(sys.argv[1:]) or input(\"Task: \")))\n")
    tools_src = "".join(code + "\n\n" for code, _ in tool_defs.values()) + "".join(f"TOOL_{k.upper()} = {json.dumps(s)}\n" for k, (_, s) in tool_defs.items())
    fname = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") + "_langgraph.py"
    head = HEADER.format(name=name, desc="A LangGraph state machine: the graph below is the board, node for node and wire for wire.", fname=fname, url=url,
                         model=model, extra_imports="from typing import TypedDict\n\nfrom langgraph.graph import END, START, StateGraph\nfrom langgraph.types import interrupt\n")
    code = head + "\n\n" + tools_src + "\n\n" + "\n\n".join(blocks.values()) + "\n\n" + "\n".join(L)
    note = "" if target == "langgraph" else "# Graph-mode designs export as LangGraph: loops and pauses are what LangGraph is for.\n"
    return {"filename": fname, "target": "langgraph", "code": note + code, "blocks": blocks, "problems": []}


# ------------------------------------------------------------------ convert a flow design into graph mode
def convert(flow: dict) -> dict:
    """Each Model with tools becomes Model → Router → tool → back to the Model, with the router's exit carrying on;
    a Critic after a Model gets a pass wire on and a revise wire back; set-up blocks wire in dotted."""
    from .runner import attaches
    nodes = {n["id"]: copy.deepcopy(n) for n in flow.get("nodes") or []}
    edges = flow.get("edges") or []
    new_nodes, new_edges = [], []
    att = defaultdict(list)
    flow_out = defaultdict(list)
    for e in edges:
        a = nodes.get(e["from"])
        if a and e["to"] in nodes:
            (att[e["to"]] if attaches(a, nodes, edges) else flow_out[e["from"]]).append(e)
    for n in nodes.values():
        n.setdefault("config", {})
        if n["type"] == "router":
            n["config"]["mode"] = "classify"
        new_nodes.append(n)
    for nid, n in nodes.items():
        if n["type"] == "llm":
            cfgs = [a for a in att[nid] if nodes[a["from"]]["type"] in CONFIG_TYPES]
            tls = [a for a in att[nid] if nodes[a["from"]]["type"] in TOOL_TYPES]
            for a in cfgs:
                new_edges.append({"from": a["from"], "to": nid})
            outs = flow_out[nid]
            if tls:
                rid = f"{nid}_router"
                new_nodes.append({"id": rid, "type": "router", "x": n["x"] + 230, "y": n["y"], "label": "Tools or done", "config": {"mode": "tools", "routes": []}})
                new_edges.append({"from": nid, "to": rid})
                for i, a in enumerate(tls):
                    t = nodes[a["from"]]
                    t["x"], t["y"] = n["x"] - 100 + i * 220, n["y"] + 190
                    new_edges.append({"from": rid, "to": t["id"]})
                    new_edges.append({"from": t["id"], "to": nid})
                src = rid
            else:
                src = nid
            for e in outs:
                to = nodes[e["to"]]
                if to["type"] == "critic":
                    new_edges.append({"from": src, "to": to["id"]})
                    new_edges.append({"from": to["id"], "to": nid, "label": "revise"})
                    for e2 in flow_out[to["id"]]:
                        new_edges.append({"from": to["id"], "to": e2["to"], "label": "pass"})
                else:
                    new_edges.append({"from": src, "to": e["to"], **({"label": e["label"]} if e.get("label") else {})})
        elif n["type"] == "critic" and not any(nodes[e["from"]]["type"] == "llm" for e in edges if e["to"] == nid):
            for e in flow_out[nid]:
                new_edges.append({"from": nid, "to": e["to"], "label": "pass"})
            src_e = next((e for e in edges if e["to"] == nid), None)
            if src_e:
                new_edges.append({"from": nid, "to": src_e["from"], "label": "revise"})
        elif n["type"] != "critic":
            for e in flow_out[nid]:
                if not (nodes[e["from"]]["type"] == "llm"):
                    new_edges.append(copy.deepcopy(e))
    # flow edges into a critic from a non-llm are already handled; dedupe
    seen, ded = set(), []
    for e in new_edges:
        k = (e["from"], e["to"], e.get("label") or "")
        if k not in seen:
            seen.add(k)
            ded.append(e)
    # place a parallel's branches back at the join as plain edges (graph mode runs parallel/join the same way)
    return {"mode": "graph", "nodes": new_nodes, "edges": ded, "state": flow.get("state") or []}


# ------------------------------------------------------------------ ready-made graph-mode designs
def _n(i, t, x, y, label="", **cfg):
    c = copy.deepcopy(BLOCKS[t]["config"])
    c.update(cfg)
    return {"id": i, "type": t, "x": x, "y": y, "config": c, **({"label": label} if label else {})}


def react_graph():
    return {"mode": "graph", "state": [], "nodes": [
        _n("in", "input", 20, 200), _n("guard", "guard", 240, 200),
        _n("sys", "prompt", 460, 30, text="You are a careful research agent. Think step by step, call tools to check facts, and cite your sources. Answer when you have enough."),
        _n("brain", "llm", 460, 200, "Model", system="", max_steps=1), _n("router", "router", 680, 200, "Tools or done", mode="tools", routes=[]),
        _n("t1", "web_search", 360, 380), _n("t2", "web_fetch", 580, 380), _n("t3", "python", 800, 380),
        _n("out", "output", 900, 200), _n("budget", "loop", 20, 380, max_calls=12)],
        "edges": [{"from": "in", "to": "guard"}, {"from": "guard", "to": "brain"}, {"from": "sys", "to": "brain"}, {"from": "brain", "to": "router"},
                  {"from": "router", "to": "t1"}, {"from": "router", "to": "t2"}, {"from": "router", "to": "t3"},
                  {"from": "t1", "to": "brain"}, {"from": "t2", "to": "brain"}, {"from": "t3", "to": "brain"}, {"from": "router", "to": "out"}]}


def reflection_graph():
    return {"mode": "graph", "state": [], "nodes": [
        _n("in", "input", 40, 200), _n("writer", "llm", 280, 200, "Writer", system="Write the best answer you can. If a reviewer sent notes, address every one."),
        _n("critic", "critic", 560, 200, "Reviewer", criteria="Correct, complete, specific, and answers exactly what was asked.", max_revisions=3),
        _n("out", "output", 820, 200), _n("budget", "loop", 40, 400, max_calls=10)],
        "edges": [{"from": "in", "to": "writer"}, {"from": "writer", "to": "critic"}, {"from": "critic", "to": "writer", "label": "revise"},
                  {"from": "critic", "to": "out", "label": "pass"}]}


def approve_actions_graph():
    return {"mode": "graph", "state": [], "nodes": [
        _n("in", "input", 40, 200), _n("brain", "llm", 280, 200, "Operator", system="You operate the company's systems through the API. Read first, then make the smallest change that does the job, and say what you changed."),
        _n("router", "router", 500, 200, "Tools or done", mode="tools", routes=[]), _n("read", "web_fetch", 240, 400, "Read"),
        _n("ok", "approval", 460, 400, "Approve the change", note="The agent wants to change something in a real system. Check the request."),
        _n("write", "http", 680, 400, "Change (API)", allow_writes=True, allowed_domains=["api.example.com"]),
        _n("out", "output", 740, 200), _n("budget", "loop", 20, 400, max_calls=12)],
        "edges": [{"from": "in", "to": "brain"}, {"from": "brain", "to": "router"}, {"from": "router", "to": "read"}, {"from": "read", "to": "brain"},
                  {"from": "router", "to": "ok"}, {"from": "ok", "to": "write"}, {"from": "write", "to": "brain"}, {"from": "router", "to": "out"}]}


def plan_replan_graph():
    return {"mode": "graph", "state": [{"name": "plan", "initial": ""}], "nodes": [
        _n("in", "input", 40, 220), _n("plan", "planner", 240, 220, "Planner", instruction="Write a short numbered plan. If work has already happened, revise the plan from where it stands."),
        _n("exec", "llm", 480, 220, "Executor", system="Carry out the next step of the plan with tools. When every step is done, answer the task."),
        _n("router", "router", 720, 220, "Tools or done", mode="tools", routes=[]), _n("t1", "web_search", 400, 420), _n("t2", "python", 620, 420),
        _n("crit", "critic", 940, 220, "Check", criteria="The task is fully answered with evidence.", max_revisions=1),
        _n("out", "output", 1160, 220), _n("budget", "loop", 20, 420, max_calls=20)],
        "edges": [{"from": "in", "to": "plan"}, {"from": "plan", "to": "exec"}, {"from": "exec", "to": "router"}, {"from": "router", "to": "t1"},
                  {"from": "router", "to": "t2"}, {"from": "t1", "to": "exec"}, {"from": "t2", "to": "exec"}, {"from": "router", "to": "crit"},
                  {"from": "crit", "to": "plan", "label": "revise"}, {"from": "crit", "to": "out", "label": "pass"}]}


GRAPH_SHELF = [
    ("lg_react", "LangGraph", "ReAct loop (graph)", "Model → router → tools → back to the model, until it answers. The classic LangGraph agent.", react_graph),
    ("lg_reflection", "LangGraph", "Reflection loop (graph)", "A writer and a reviewer: drafts go round until they pass or the limit is reached.", reflection_graph),
    ("lg_approve", "LangGraph", "Act with approval (graph)", "Reads freely; every change to a real system waits for a person, and a decline goes back to the model.", approve_actions_graph),
    ("lg_plan", "LangGraph", "Plan, act, replan (graph)", "Plans, works through the plan with tools, and replans when the check fails.", plan_replan_graph),
]
