"""Graph mode: the LangGraph way, as in DNN's Agent lab. The canvas is a state machine.

Each block is a node that reads the shared state and says where control goes next. A Model makes ONE call per
visit and appends its reply to the messages; a Router after it dispatches the tool calls to the tool blocks wired
out of it (each tool then follows its own wire, usually back to the Model) or, when the model answered in text,
follows its exit wire. A Critic follows its "pass" wire or sends the draft back along "revise". Loops are drawn on
the board and bounded by the run's model-call budget, revision limits and a visit cap. Approvals on a tool's path
pause the run; a decline goes back to the model as that tool's result.

The same governed engine runs it: every model call is metered and screened, every visit leaves a checkpoint with
the state, and a paused or forked run resumes from a checkpoint's state."""
from __future__ import annotations

import asyncio
import copy
import json
import re
import time
from collections import defaultdict

from ..services import governance as G
from . import tools
from .runner import BLOCKS, INJECTION, PII, TOOL_OF, GraphError, Paused

CONFIG_TYPES = {"prompt", "context", "summarizer", "long_mem", "loop"}
TOOL_TYPES = {"web_search", "web_fetch", "http", "python", "knowledge", "sub_agent", "agent", "mcp", "browser", "sandbox", "files"}
MAX_VISITS = 200
DEFAULT_BUDGET = 25


def ekey(e: dict) -> str:
    return f"{e.get('from')}>{e.get('to')}>{e.get('label') or ''}"


def is_config(n: dict) -> bool:
    return n.get("type") in CONFIG_TYPES


def validate_graph(graph: dict) -> list[str]:
    nodes = {n.get("id"): n for n in graph.get("nodes") or []}
    edges = graph.get("edges") or []
    errs = []
    if not nodes:
        return ["The canvas is empty"]
    if any(n.get("type") not in BLOCKS for n in nodes.values()):
        return ["Unknown block type"]
    if sum(1 for n in nodes.values() if n["type"] == "input") != 1:
        errs.append("Add exactly one Input block")
    if not any(n["type"] == "output" for n in nodes.values()):
        errs.append("Add at least one Output block")
    out = defaultdict(list)
    for e in edges:
        a, b = nodes.get(e.get("from")), nodes.get(e.get("to"))
        if not a or not b:
            errs.append("An arrow points at a block that no longer exists")
            continue
        if a["type"] == "loop" or b["type"] == "loop":
            errs.append("The Step budget block sits on its own; remove its arrows")
            continue
        if is_config(a) and b["type"] != "llm":
            errs.append(f"{BLOCKS[a['type']]['label']} sets up a Model: wire it into a Model block")
        if b["type"] == "input" or is_config(b):
            errs.append(f"Nothing flows into {BLOCKS[b['type']]['label']}")
        if not is_config(a):
            out[a["id"]].append((e, b))
    for nid, n in nodes.items():
        t = n["type"]
        if t in TOOL_TYPES:
            ins = [e for e in edges if e.get("to") == nid and nodes.get(e.get("from"), {}).get("type") in ("router", "approval")]
            if not ins:
                errs.append(f"{n.get('label') or BLOCKS[t]['label']} is a tool: wire it out of a Router (the router dispatches the model's calls)")
            if not out[nid]:
                errs.append(f"{n.get('label') or BLOCKS[t]['label']} needs a wire out, usually back to the Model that called it")
        if t == "router":
            exits = [b for e, b in out[nid] if b["type"] not in TOOL_TYPES and b["type"] != "approval"]
            routes = (n.get("config") or {}).get("routes") or []
            if (n.get("config") or {}).get("mode") != "classify" and len(exits) > 1:
                errs.append(f"{n.get('label') or 'A Router'} has more than one exit; a tool router has one wire for 'done'")
            if (n.get("config") or {}).get("mode") == "classify" and any((e.get("label") or "") not in routes for e, _ in out[nid]):
                errs.append(f"Each arrow out of {n.get('label') or 'a classifying Router'} needs one of its route labels")
        if t == "critic":
            labels = {(e.get("label") or "") for e, _ in out[nid]}
            if "revise" not in labels:
                errs.append(f"{n.get('label') or 'A Critic'} needs a 'revise' wire back to the model that wrote the draft")
            if not labels - {"revise"}:
                errs.append(f"{n.get('label') or 'A Critic'} needs a 'pass' wire for drafts that pass")
        if t in ("agent",) and not ((n.get("config") or {}).get("build_id") or ((n.get("config") or {}).get("graph") or {}).get("nodes")):
            errs.append(f"{n.get('label') or 'An Agent block'} has no agent chosen")
        if t not in ("output",) and not is_config(n) and t != "loop" and not out[nid]:
            errs.append(f"{n.get('label') or BLOCKS[t]['label']} has no wire out: control would stop there")
    # every cycle must pass through a Model (bounded by the call budget) or a Critic's revise wire
    adj = defaultdict(list)
    for e in edges:
        if e.get("from") in nodes and e.get("to") in nodes and not is_config(nodes[e["from"]]):
            adj[e["from"]].append(e["to"])
    color, bad = {}, []

    def dfs(v, path):
        color[v] = 1
        for w in adj[v]:
            if color.get(w) == 1:
                cyc = path[path.index(w):] if w in path else [w]
                if not any(nodes[x]["type"] in ("llm", "critic", "planner") for x in cyc):
                    bad.append(cyc)
            elif not color.get(w):
                dfs(w, path + [w])
        color[v] = 2
    for v in nodes:
        if not color.get(v):
            dfs(v, [v])
    if bad:
        errs.append("A loop with no Model in it would spin without limit")
    return sorted(set(errs))


def _snap(state: dict) -> dict:
    s = copy.deepcopy(state)
    s["messages"] = [{**m, "content": str(m.get("content") or "")[:4000]} for m in s.get("messages", [])][-40:]
    s.pop("_ctx", None)
    return s


class GraphRun:
    """Runs one graph-mode design on a parent Execution (which meters, traces and budgets)."""

    def __init__(self, ex, graph: dict, task: str):
        self.ex, self.g, self.task = ex, graph, task
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.edges = graph.get("edges") or []
        self.out = defaultdict(list)
        self.cfg_in = defaultdict(list)
        for e in self.edges:
            a = self.nodes.get(e["from"])
            if a is None or e["to"] not in self.nodes:
                continue
            (self.cfg_in[e["to"]] if is_config(a) else self.out[e["from"]]).append(e)
        loop = next((n for n in self.nodes.values() if n["type"] == "loop"), None)
        if ex.budget is None:
            ex.budget = int((loop.get("config") or {}).get("max_calls") or DEFAULT_BUDGET) if loop else DEFAULT_BUDGET
        self.ctxs: dict = {}
        self.toolmap: dict = {}  # llm id -> {tool name: (tool node, approval node or None)}

    def label(self, n):
        return n.get("label") or BLOCKS[n["type"]]["label"]

    def nxt(self, nid: str, want: str | None = None):
        es = self.out[nid]
        if want is not None:
            e = next((e for e in es if (e.get("label") or "") == want), None)
            return (e["to"], [ekey(e)]) if e else (None, [])
        return (es[0]["to"], [ekey(es[0])]) if es else (None, [])

    # ---------------------------------------------------------------- tools offered to a model: those out of the router after it
    def _router_after(self, llm_id: str):
        for e in self.out[llm_id]:
            if self.nodes[e["to"]]["type"] == "router":
                return self.nodes[e["to"]]
        return None

    async def _ctx_for(self, llm: dict):
        if llm["id"] in self.ctxs:
            return self.ctxs[llm["id"]]
        ex = self.ex
        ctx = tools.Ctx(person=ex.person, company_id=ex.company_id, run_depth=ex.depth, trace=ex.trace)
        cfg_nodes = [self.nodes[e["from"]] for e in self.cfg_in[llm["id"]]]
        names, extra_sys, mems, _, summ = await ex._tools_for(llm, cfg_nodes, ctx)
        tmap = {}
        r = self._router_after(llm["id"])
        if r and (r.get("config") or {}).get("mode") != "classify":
            for e in self.out[r["id"]]:
                t = self.nodes[e["to"]]
                gate = None
                if t["type"] == "approval":
                    gate, nxt = t, self.out[t["id"]]
                    t = self.nodes[nxt[0]["to"]] if nxt else None
                if t is None or t["type"] not in TOOL_TYPES:
                    continue
                before = set(ctx.extra)
                got, _, _, _, _ = await ex._tools_for(llm, [t], ctx)
                for nm in got + [k for k in ctx.extra if k not in before]:
                    tmap[nm] = (t, gate)
                    if nm not in names and nm in tools.REGISTRY:
                        names.append(nm)
        self.toolmap[llm["id"]] = tmap
        self.ctxs[llm["id"]] = (ctx, names, extra_sys, mems, summ)
        return self.ctxs[llm["id"]]

    # ---------------------------------------------------------------- one visit to each kind of node
    async def visit(self, n: dict, st: dict, approved: set) -> tuple[str | None, str, list]:
        """Returns (next node id, what this visit produced, arrows taken)."""
        ex, t, c = self.ex, n["type"], n.get("config") or {}
        if t == "input":
            st["task"] = self.task
            st["messages"] = [{"role": "user", "content": self.task}]
            st["last_text"] = self.task
            nid, lit = self.nxt(n["id"])
            return nid, self.task, lit
        if t == "guard":
            msg = st["messages"][-1] if st["messages"] else {"content": ""}
            val = str(msg.get("content") or "")[: int(c.get("max_chars") or 20000)]
            if c.get("block_injection", True) and INJECTION.search(val):
                raise G.Blocked(400, "guard_blocked", "The guard blocked this input (possible prompt injection)")
            if c.get("redact_pii", True):
                for rx, rep in PII:
                    val = rx.sub(rep, val)
            if st["messages"]:
                st["messages"][-1]["content"] = val
            st["last_text"] = val
            nid, lit = self.nxt(n["id"])
            return nid, val, lit
        if t == "llm":
            return await self._llm(n, c, st)
        if t == "router":
            return await self._router(n, c, st, approved)
        if t in TOOL_TYPES:  # reached directly (not dispatched): run it on the last text, as a step
            nid, lit = self.nxt(n["id"])
            return nid, "(a tool runs when a router dispatches a model's call to it)", lit
        if t == "planner":
            if ex.spent:
                nid, lit = self.nxt(n["id"])
                return nid, "(budget used up)", lit
            plan = await ex.ask(G.pick_model(c.get("model") or None), c.get("instruction") or BLOCKS["planner"]["config"]["instruction"],
                                st["task"] + ("\n\nWhat has happened so far:\n" + st["last_text"] if len(st["messages"]) > 1 else ""), "other")
            st["plan"] = plan
            st["messages"].append({"role": "user", "content": "Plan:\n" + plan})
            nid, lit = self.nxt(n["id"])
            return nid, plan, lit
        if t == "critic":
            return await self._critic(n, c, st)
        if t == "approval":
            if n["id"] not in approved:
                raise Paused(n, st["last_text"])
            approved.discard(n["id"])
            nid, lit = self.nxt(n["id"])
            return nid, "approved", lit
        if t == "agent":
            out = await ex._run_agent_block(n, st["last_text"])
            st["messages"].append({"role": "assistant", "content": out})
            st["last_text"] = out
            nid, lit = self.nxt(n["id"])
            return nid, out, lit
        if t == "parallel":
            return await self._parallel(n, st, approved)
        if t == "merge":
            nid, lit = self.nxt(n["id"])
            return nid, st["last_text"], lit
        if t == "output":
            st["answer"] = st["last_text"]
            return None, st["answer"], []
        nid, lit = self.nxt(n["id"])
        return nid, "", lit

    async def _llm(self, n, c, st):
        ex = self.ex
        if ex.spent:
            st["pending"] = []
            nid, lit = self.nxt(n["id"])
            return nid, "(step budget used up: no more model calls)", lit
        ctx, names, extra_sys, mems, summ = await self._ctx_for(n)
        system = c.get("system") or ""
        for mode, txt in extra_sys:
            system = txt if mode == "replace" else system + "\n\n" + txt
        system = re.sub(r"\{state\.(\w+)\}", lambda m: str(st.get("fields", {}).get(m.group(1), st.get(m.group(1), "")))[:4000], system)
        recalled = ex._recall(mems, st["task"]) if mems and not st.get("_recalled", {}).get(n["id"]) else ""
        if recalled:
            system += "\n\nNotes from earlier runs (may be out of date):\n" + recalled
            st.setdefault("_recalled", {})[n["id"]] = True
        if summ:
            st["messages"] = await ex._fold(n, st["messages"], summ, G.pick_model(c.get("model") or None), "other")
        schemas = tools.schemas(names, ctx) if names or ctx.extra else []
        model = G.pick_model(c.get("model") or None)
        t0 = time.monotonic()
        r = await ex.chat(model, system, st["messages"], schemas or None, "other", temperature=c.get("temperature"),
                          max_tokens=int(c.get("max_tokens") or 2048))
        ex.step(n, model=model, output=r.text or ("asks for " + ", ".join(x["name"] for x in r.tool_calls)), tokens=r.input_tokens + r.output_tokens,
                cost=r.cost, ms=int((time.monotonic() - t0) * 1000))
        st["messages"].append({"role": "assistant", "content": r.text, **({"tool_calls": r.tool_calls} if r.tool_calls else {})})
        st["pending"] = list(r.tool_calls or [])
        st["last_llm"] = n["id"]
        if r.text and not r.tool_calls:
            st["last_text"] = r.text
            if c.get("write_to"):
                st.setdefault("fields", {})[c["write_to"]] = r.text
            ex._remember(mems, st["task"], r.text)
        nid, lit = self.nxt(n["id"])
        return nid, r.text or ("asks for " + ", ".join(x["name"] for x in r.tool_calls)), lit

    async def _router(self, n, c, st, approved):
        ex = self.ex
        if c.get("mode") == "classify":
            routes = [r for r in c.get("routes") or [] if r]
            ans = await ex.ask(G.pick_model(c.get("model") or None), f"{c.get('instruction') or 'Classify the message.'} Reply with exactly one word "
                                                                    f"from this list and nothing else: {', '.join(routes)}.", st["last_text"], "other")
            low = ans.strip().lower()
            choice = next((r for r in routes if low.startswith(r.lower())), None) or next((r for r in routes if r.lower() in st["last_text"].lower()), routes[-1] if routes else "")
            nid, lit = self.nxt(n["id"], choice)
            return nid, f"route: {choice}", lit
        pending = st.get("pending") or []
        llm_id = st.get("last_llm")
        if not pending or not llm_id:
            exit_e = next((e for e in self.out[n["id"]] if self.nodes[e["to"]]["type"] not in TOOL_TYPES and self.nodes[e["to"]]["type"] != "approval"), None)
            return (exit_e["to"] if exit_e else None), "done: the model answered", ([ekey(exit_e)] if exit_e else [])
        ctx = (await self._ctx_for(self.nodes[llm_id]))[0]
        tmap = self.toolmap.get(llm_id, {})
        lit, after, ran = [], None, []
        for call in list(pending):
            tool_node, gate = tmap.get(call["name"], (None, None))
            if gate is not None and call["id"] not in approved:
                st["pending"] = pending[pending.index(call):]
                raise Paused(gate, f"{call['name']}({json.dumps(call['arguments'])[:600]})")
            if gate is not None and call["id"] in st.get("declined", []):
                res = "A person declined this action. Do not try it again; explain what you would have done."
            else:
                res = await tools.invoke(ctx, call["name"], call["arguments"])
            st["messages"].append({"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": res})
            st["pending"] = [p for p in st["pending"] if p["id"] != call["id"]]
            if tool_node is not None:
                ex.step(tool_node, tool=call["name"], arguments=json.dumps(call["arguments"])[:600], output=res)
                ex.checkpoints.append({"node": tool_node["id"], "type": tool_node["type"], "label": self.label(tool_node), "input": json.dumps(call["arguments"])[:2000],
                                       "output": res[:8000], "lit": [], "t": int((time.monotonic() - ex.t0) * 1000), "replayed": False,
                                       "state": _snap(st), "next": None})
                for e in self.edges:
                    if e["from"] == n["id"] and e["to"] in (tool_node["id"], gate["id"] if gate else None):
                        lit.append(ekey(e))
                if gate is not None:
                    lit += [ekey(e) for e in self.out[gate["id"]]]
                te = self.out[tool_node["id"]]
                if te and after is None:
                    after = te[0]["to"]
                    lit.append(ekey(te[0]))
            ran.append(call["name"])
        st["pending"] = []
        return (after or llm_id), "ran " + ", ".join(ran), lit

    async def _critic(self, n, c, st):
        ex = self.ex
        laps = int(c.get("max_revisions") if c.get("max_revisions") is not None else 2)
        done = st.setdefault("revisions", {}).get(n["id"], 0)
        pass_e = next((e for e in self.out[n["id"]] if (e.get("label") or "") != "revise"), None)
        rev_e = next((e for e in self.out[n["id"]] if (e.get("label") or "") == "revise"), None)
        if ex.spent:
            return pass_e["to"], "step budget used up: passed on unreviewed", [ekey(pass_e)]
        verdict = await ex.ask(G.pick_model(c.get("model") or None),
                               "You review a draft answer against these criteria: " + (c.get("criteria") or "") +
                               "\nIf the draft meets them, reply with exactly PASS. Otherwise reply with short, specific notes on what to fix.",
                               f"Original task:\n{st['task']}\n\nDraft answer:\n{st['last_text']}", "other")
        if verdict.strip().upper().startswith("PASS") or done >= laps or rev_e is None:
            note = "passed" if verdict.strip().upper().startswith("PASS") else f"still not passing after {done} revisions; sent on"
            return pass_e["to"], note, [ekey(pass_e)]
        st["revisions"][n["id"]] = done + 1
        st["messages"].append({"role": "user", "content": f"A reviewer sent your draft back. Their notes:\n{verdict}\n\nWrite the revised answer."})
        return rev_e["to"], "sent back: " + verdict[:300], [ekey(rev_e)]

    async def _parallel(self, n, st, approved):
        branches = self.out[n["id"]]
        join = None

        async def branch(e):
            nonlocal join
            s2 = copy.deepcopy(st)
            cur, visits = e["to"], 0
            while cur and visits < 60:
                node = self.nodes[cur]
                if node["type"] == "merge":
                    join = cur
                    break
                visits += 1
                cur, out, _ = await self.visit(node, s2, approved)
                self._cp(node, out, cur, s2, [])
            return s2.get("last_text", "")
        outs = await asyncio.gather(*(branch(e) for e in branches))
        labels = [self.label(self.nodes[e["to"]]) for e in branches]
        st["messages"].append({"role": "user", "content": "\n\n".join(f"From {lb}:\n{o}" for lb, o in zip(labels, outs))})
        jn = self.nodes.get(join) if join else None
        if jn and (jn.get("config") or {}).get("instruction"):
            st["last_text"] = await self.ex.ask(G.pick_model((jn.get("config") or {}).get("model") or None), jn["config"]["instruction"],
                                                st["messages"][-1]["content"], "other")
            st["messages"].append({"role": "assistant", "content": st["last_text"]})
        else:
            st["last_text"] = st["messages"][-1]["content"]
        if jn:
            self._cp(jn, st["last_text"], None, st, [])
            nid, lit = self.nxt(jn["id"])
            return nid, f"{len(branches)} branches joined", [ekey(e) for e in branches] + lit
        return None, "branches never met at a Join", []

    def _cp(self, n, out, nxt, st, lit):
        ex = self.ex
        ex.checkpoints.append({"node": n["id"], "type": n["type"], "label": self.label(n), "input": str((st["messages"][-2] if len(st["messages"]) > 1 else {"content": st.get("task", "")}).get("content") or "")[:4000],
                               "output": str(out)[:8000], "lit": lit, "t": int((time.monotonic() - ex.t0) * 1000), "replayed": False,
                               "state": _snap(st), "next": nxt})

    # ---------------------------------------------------------------- the walk
    async def run(self, resume: dict | None = None) -> tuple[str, list]:
        errs = validate_graph(self.g)
        if errs:
            raise GraphError("; ".join(errs))
        approved = set()
        if resume:
            st, cur = copy.deepcopy(resume["state"]), resume["node"]
            approved |= set(resume.get("approved") or [])
            if resume.get("declined"):
                st.setdefault("declined", []).extend(resume["declined"])
                approved |= set(resume["declined"])
        else:
            st = {"task": self.task, "messages": [], "fields": {f.get("name"): f.get("initial", "") for f in self.g.get("state") or [] if f.get("name")},
                  "last_text": "", "pending": []}
            cur = next(n["id"] for n in self.nodes.values() if n["type"] == "input")
        visits = 0
        outputs = []
        while cur:
            visits += 1
            if visits > MAX_VISITS:
                raise GraphError(f"The run passed {MAX_VISITS} blocks without finishing; check the loops")
            n = self.nodes[cur]
            try:
                nxt, out, lit = await self.visit(n, st, approved)
            except Paused as p:
                p.resume = {"node": cur, "state": _snap(st) | {"messages": st["messages"]}, "pending": st.get("pending") or []}
                p.call_ids = [x["id"] for x in st.get("pending") or []]
                self.ex.step(p.node, output="waiting for a person to approve", note=(p.node.get("config") or {}).get("note") or "")
                raise
            if n["type"] not in ("llm",) and out:
                self.ex.step(n, output=out)
            self._cp(n, out, nxt, st, lit)
            if self.ex.on_checkpoint:
                self.ex.on_checkpoint(self.ex)
            if n["type"] == "output":
                outputs.append((n, st["answer"]))
            cur = nxt
        self.ex.state_outputs, self.ex.state_active = {}, []
        self.ex.final_state = _snap(st)
        return ("\n\n".join(v for _, v in outputs) if outputs else st.get("last_text", "")), outputs
