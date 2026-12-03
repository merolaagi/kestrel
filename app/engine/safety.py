"""The Safety tab, after DNN's Agent lab: read the wiring before anything runs.

Checks that every model that can change things has a person in front of it, that outside text (web pages, search
results, documents, MCP output) cannot steer a model that can act unapproved, that guardrails cannot be routed
around, and that the run has a bound on how many model calls it can make. Findings marked "block" stop a publish."""
from __future__ import annotations

import json
from collections import defaultdict

from .runner import BLOCKS, CHANGES, attaches

UNTRUSTED = {"web_search": "web search results", "web_fetch": "web pages", "knowledge": "documents",
             "mcp": "an MCP server's output", "browser": "pages in the test browser", "sandbox": "output of programs in the sandbox", "files": "files from the Files library", "http": "API responses"}


def _writes(a: dict) -> bool:
    c = a.get("config") or {}
    return (a["type"] == "http" and bool(c.get("allow_writes"))) or (a["type"] == "mcp" and c.get("effects", CHANGES) == CHANGES) or (a["type"] == "browser" and c.get("mode", "act") == "act") or (a["type"] == "sandbox" and c.get("network") == "allowlist")


def _label(n: dict) -> str:
    return n.get("label") or BLOCKS.get(n.get("type"), {}).get("label", n.get("type"))


def most_calls(graph: dict) -> int:
    """An upper bound on model calls in one run (not counting agents used as blocks)."""
    if graph.get("mode") == "graph":
        from .graphkit import most_calls as mc
        return mc(graph)
    nodes = graph.get("nodes") or []
    total = 0
    crit_src = {}
    edges = graph.get("edges") or []
    by = {n["id"]: n for n in nodes}
    for e in edges:
        b = by.get(e.get("to"))
        if b and b["type"] == "critic":
            crit_src[b["id"]] = by.get(e.get("from"))
    for n in nodes:
        c = n.get("config") or {}
        t = n["type"]
        if t == "llm":
            total += int(c.get("max_steps") or 6) + 1
        elif t in ("router", "planner") or (t == "merge" and c.get("instruction")):
            total += 1
        elif t == "critic":
            laps = int(c.get("max_revisions") if c.get("max_revisions") is not None else 2)
            src = crit_src.get(n["id"])
            per = (int((src.get("config") or {}).get("max_steps") or 6) + 1) if src and src["type"] == "llm" else 0
            total += (laps + 1) + laps * per
        elif t == "output" and c.get("schema"):
            total += int(c.get("retries") or 0)
    return total


def analyze(graph: dict) -> dict:
    if graph.get("mode") == "graph":
        from .graphkit import analyze as analyze_graph
        return analyze_graph(graph)
    nodes = {n["id"]: n for n in graph.get("nodes") or []}
    edges = graph.get("edges") or []
    find = []

    def add(level, title, detail, ids=()):
        find.append({"level": level, "title": title, "detail": detail, "nodes": list(ids)})

    flow, attach = defaultdict(list), defaultdict(list)
    for e in edges:
        a, b = nodes.get(e.get("from")), nodes.get(e.get("to"))
        if not a or not b:
            continue
        if attaches(a, nodes, edges):
            attach[b["id"]].append(a)
        else:
            flow[a["id"]].append(b["id"])
    start = next((n["id"] for n in nodes.values() if n["type"] == "input"), None)

    def reach(stop_types: set) -> set:
        """Blocks reachable from Input without passing through a block of one of these types."""
        if start is None:
            return set()
        seen, todo = {start}, [start]
        while todo:
            v = todo.pop()
            for w in flow[v]:
                if w in seen:
                    continue
                seen.add(w)
                if nodes[w]["type"] not in stop_types:
                    todo.append(w)
        return seen

    unapproved = reach({"approval"})
    unguarded = reach({"guard"})
    for nid, n in nodes.items():
        if n["type"] != "llm":
            continue
        att = attach[nid]
        writers = [a for a in att if _writes(a)]
        outside = [a for a in att if a["type"] in UNTRUSTED]
        if writers and nid in unapproved:
            add("block", f"{_label(n)} can change things with no person in front of it",
                f"{', '.join(_label(a) for a in writers)} can write to real systems. Put a Human approval block on the path "
                f"before {_label(n)}, or turn writes off.", [nid] + [a["id"] for a in writers])
        if writers and outside:
            add("warn" if nid not in unapproved else "block",
                f"Outside text can steer {_label(n)}, which can act",
                f"{', '.join(UNTRUSTED[a['type']] for a in outside)} reach a model that also has {', '.join(_label(a) for a in writers)}. "
                "Hidden instructions in that text could trigger a write. Split reading and acting into two models, with approval between.",
                [nid] + [a["id"] for a in outside + writers])
        elif outside:
            add("info", f"{_label(n)} reads outside text",
                f"{', '.join(UNTRUSTED[a['type']] for a in outside)} may carry instructions. It cannot change anything, so the risk is a wrong answer, not a wrong action.",
                [nid])
        if any(a["type"] == "python" for a in att) and nid in unguarded and not any(x["type"] == "guard" for x in nodes.values()):
            add("info", f"{_label(n)} runs code",
                "Code runs in a sandbox with no network or secrets. A Guard after Input keeps injected instructions out of what it writes.", [nid])
    guards = [n for n in nodes.values() if n["type"] == "guard"]
    outs = [n for n in nodes.values() if n["type"] == "output"]
    if guards:
        around = [o for o in outs if o["id"] in unguarded]
        if around:
            add("warn", "A guardrail can be routed around",
                f"There is a path from Input to {', '.join(_label(o) for o in around)} that passes no Guard.", [o["id"] for o in around])
    elif start:
        add("info", "Nothing screens the input", "Add a Guard after Input to redact personal data and stop prompt injection.", [start])
    budget = next((n for n in nodes.values() if n["type"] == "loop"), None)
    worst = most_calls(graph)
    if budget:
        lim = int((budget.get("config") or {}).get("max_calls") or 24)
        add("ok", f"Bounded: at most {min(lim, worst) if worst else lim} model calls per run",
            f"The Step budget allows {lim}; the design could make up to {worst}.", [budget["id"]])
    elif worst > 30:
        add("warn", f"A run could make up to {worst} model calls",
            "Each model is held only by its own tool steps. Add a Step budget block to cap the whole run.", [])
    else:
        add("ok", f"Bounded: at most {worst} model calls per run", "Every model has a tool-step limit and every critic a revision limit.", [])
    for nid, n in nodes.items():
        c = n.get("config") or {}
        if n["type"] == "router":
            routes = [r.lower() for r in c.get("routes") or []]
            if not any(r in ("other", "else", "default", "general") for r in routes):
                add("info", f"{_label(n)} has no catch-all route", "Odd inputs go down the last route. Add one called 'other'.", [nid])
        if n["type"] == "critic" and int(c.get("max_revisions") if c.get("max_revisions") is not None else 2) == 0:
            add("info", f"{_label(n)} never sends work back", "With 0 revisions it only rewrites or passes.", [nid])
        if n["type"] == "output" and (c.get("schema") or "").strip():
            try:
                json.loads(c["schema"])
            except ValueError:
                add("block", f"{_label(n)}'s JSON schema is not valid JSON", "Fix the schema or clear it.", [nid])
        if n["type"] == "approval" and nid not in reach(set()):
            add("warn", f"{_label(n)} is never reached", "No path from Input leads to it.", [nid])
        if n["type"] == "parallel" and len(flow[nid]) < 2:
            add("info", f"{_label(n)} has fewer than two branches", "Wire two or more blocks out of it.", [nid])
    for nid, n in nodes.items():
        if n["type"] in ("llm", "planner", "router", "critic", "merge", "output", "approval", "guard", "agent", "parallel") and start and nid not in reach(set()) and not attaches(n, nodes, edges):
            add("warn", f"{_label(n)} is not connected to Input", "It will never run.", [nid])
    order = {"block": 0, "warn": 1, "info": 2, "ok": 3}
    find.sort(key=lambda f: order[f["level"]])
    return {"findings": find, "blocking": sum(1 for f in find if f["level"] == "block"), "most_calls": worst}
