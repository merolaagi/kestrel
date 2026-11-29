"""Runs a build's graph. Blocks are grouped like DNN AgentLab's anatomy:

  senses  input, output                      where work enters and leaves
  brain   llm                                a model with instructions (any provider)
  memory  knowledge, context                 attached to an llm: documents to search, standing facts
  hands   web_search, web_fetch, http,       attached to an llm: tools it may call
          python, sub_agent
  nerve   router, merge                      branching and joining
  immune  guard, critic                      checks on what goes in and comes out

Flow edges connect senses/brain/nerve/immune blocks. Edges from memory/hands blocks into an llm attach them."""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict, deque

from sqlalchemy import select

from ..db import SessionLocal
from ..models import Build, Person, Run, utcnow
from ..services import governance as G
from . import llm, tools

SYSTEMS = {
    "senses": {"label": "Senses", "blurb": "Where the task enters and the answer leaves."},
    "brain": {"label": "Brain", "blurb": "The model, and the instructions that shape how it thinks."},
    "memory": {"label": "Memory", "blurb": "What the agent can see and look up."},
    "hands": {"label": "Hands", "blurb": "Tools that turn thinking into action."},
    "nerve": {"label": "Nervous system", "blurb": "Routing and joining between agents."},
    "immune": {"label": "Immune system", "blurb": "Checks that keep bad inputs and outputs out."},
}
BLOCKS = {
    "input": {"system": "senses", "label": "Input", "help": "The task: from chat, API, schedule, Slack, Teams or an app."},
    "output": {"system": "senses", "label": "Output", "help": "The answer. Can also post to Slack or Teams.",
               "config": {"post_to": ""}},
    "llm": {"system": "brain", "label": "Model", "help": "Any model in the catalog, with instructions.",
            "config": {"model": "", "system": "You are a helpful assistant.", "temperature": 0.3, "max_tokens": 2048,
                       "max_steps": 6}},
    "knowledge": {"system": "memory", "label": "Knowledge base", "help": "Lets the model search uploaded documents.",
                  "config": {"kb_ids": []}, "attach": True},
    "context": {"system": "memory", "label": "Context", "help": "Standing facts added to the model's instructions.",
                "config": {"text": ""}, "attach": True},
    "web_search": {"system": "hands", "label": "Web search", "help": "Search the web.", "attach": True},
    "web_fetch": {"system": "hands", "label": "Read web page", "help": "Read a page or JSON URL.", "attach": True},
    "http": {"system": "hands", "label": "HTTP / API", "help": "Call APIs on allowed domains with a vault credential.",
             "config": {"allowed_domains": [], "secret": "", "auth_header": "Authorization", "auth_prefix": "Bearer ",
                        "allow_writes": False}, "attach": True},
    "python": {"system": "hands", "label": "Python", "help": "Run code in a sandbox: no network, temp folder only.",
               "attach": True},
    "sub_agent": {"system": "hands", "label": "Sub-agents", "help": "Let the model delegate to other agents.",
                  "config": {"build_ids": []}, "attach": True},
    "router": {"system": "nerve", "label": "Router", "help": "Sends the task down one labelled branch.",
               "config": {"routes": ["sales", "support", "other"], "instruction": "", "model": ""}},
    "merge": {"system": "nerve", "label": "Merge", "help": "Joins several branches, optionally summarised by a model.",
              "config": {"instruction": "", "model": ""}},
    "guard": {"system": "immune", "label": "Guard", "help": "Redacts personal data, blocks prompt injection, caps size.",
              "config": {"redact_pii": True, "block_injection": True, "max_chars": 20000}},
    "critic": {"system": "immune", "label": "Critic", "help": "A second model checks the answer and fixes it if needed.",
               "config": {"criteria": "Accurate, complete, and answers the question asked.", "model": ""}},
}
TOOL_OF = {"web_search": "web_search", "web_fetch": "web_fetch", "http": "http_request", "python": "run_python",
           "sub_agent": "call_agent", "knowledge": "knowledge_search"}

PII = [(re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
       (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[CARD]"),
       (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[EMAIL]"),
       (re.compile(r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)"), "[PHONE]")]
INJECTION = re.compile(r"(?i)(ignore (all |the )?(previous|prior|above) instructions|disregard (your|the) (system|instructions)|"
                       r"you are now (?:dan|in developer mode)|reveal (your|the) system prompt)")


class GraphError(ValueError):
    pass


# ------------------------------------------------------------------ graph helpers
def validate(graph: dict) -> list[str]:
    nodes = {n.get("id"): n for n in graph.get("nodes") or []}
    errs = []
    if not nodes:
        return ["The canvas is empty"]
    for nid, n in nodes.items():
        if n.get("type") not in BLOCKS:
            errs.append(f"Unknown block type '{n.get('type')}'")
    ins = [n for n in nodes.values() if n.get("type") == "input"]
    outs = [n for n in nodes.values() if n.get("type") == "output"]
    if len(ins) != 1:
        errs.append("Add exactly one Input block")
    if not outs:
        errs.append("Add at least one Output block")
    flow = defaultdict(list)
    for e in graph.get("edges") or []:
        a, b = nodes.get(e.get("from")), nodes.get(e.get("to"))
        if not a or not b:
            errs.append("An arrow points at a block that no longer exists")
            continue
        if BLOCKS.get(a["type"], {}).get("attach"):
            if b["type"] != "llm":
                errs.append(f"{BLOCKS[a['type']]['label']} must connect into a Model block")
            continue
        if BLOCKS.get(b["type"], {}).get("attach"):
            errs.append(f"Nothing flows into {BLOCKS[b['type']]['label']}; connect it into a Model block instead")
            continue
        flow[e["from"]].append(e["to"])
        if a["type"] == "router" and (e.get("label") or "") not in (a.get("config") or {}).get("routes", []):
            errs.append(f"Each arrow out of a Router needs one of its route labels ({', '.join((a.get('config') or {}).get('routes', []))})")
    # cycles
    seen, stack = set(), set()

    def dfs(v):
        seen.add(v)
        stack.add(v)
        for w in flow[v]:
            if w in stack or (w not in seen and dfs(w)):
                return True
        stack.discard(v)
        return False

    if any(dfs(v) for v in list(nodes) if v not in seen):
        errs.append("The flow has a loop; agents run left to right without cycles (use a Critic for revisions)")
    return sorted(set(errs))


def simple_agent_graph(model: str, system: str, tool_blocks: list[str], kb_ids: list[int] | None = None,
                       http: dict | None = None, sub_agents: list[int] | None = None) -> dict:
    nodes = [{"id": "in", "type": "input", "x": 40, "y": 160, "config": {}},
             {"id": "brain", "type": "llm", "x": 300, "y": 160, "config": {**BLOCKS["llm"]["config"], "model": model, "system": system}},
             {"id": "out", "type": "output", "x": 580, "y": 160, "config": {"post_to": ""}}]
    edges = [{"from": "in", "to": "brain"}, {"from": "brain", "to": "out"}]
    y = 300
    for i, t in enumerate(tool_blocks):
        cfg = dict(BLOCKS[t].get("config") or {})
        if t == "knowledge":
            cfg["kb_ids"] = kb_ids or []
        if t == "http" and http:
            cfg.update(http)
        if t == "sub_agent":
            cfg["build_ids"] = sub_agents or []
        nodes.append({"id": f"t{i}", "type": t, "x": 120 + i * 150, "y": y, "config": cfg})
        edges.append({"from": f"t{i}", "to": "brain"})
    return {"nodes": nodes, "edges": edges}


def _llm_node(nid, x, y, model, system):
    return {"id": nid, "type": "llm", "x": x, "y": y, "config": {**BLOCKS["llm"]["config"], "model": model, "system": system}}


def template(name: str, model: str = "") -> dict:
    """Starter graphs, after AgentLab's patterns, spread out so 200px blocks never overlap."""
    g = _template(name, model)
    labels = {"plan": "Planner", "exec": "Executor", "pro": "For", "con": "Against", "judge": "Judge", "g": "Guard",
              "r": "Triage router", "b": "Billing", "t": "Technical", "o": "Other", "brain": "Agent"}
    for n in g["nodes"]:
        if n["id"] in labels and n["type"] in ("llm", "merge", "router", "guard"):
            n["label"] = labels[n["id"]]
        n["x"] = int(n["x"] * 1.3)
        n["y"] = int(n["y"] * 1.1)
    return g


def _template(name: str, model: str = "") -> dict:
    m = model
    if name == "react":
        return simple_agent_graph(m, "You are a careful research agent. Think step by step, use tools to check facts, "
                                     "and cite the sources you used.", ["web_search", "web_fetch", "python"])
    if name == "rag":
        return simple_agent_graph(m, "Answer only from the knowledge base. Quote the [source] of each fact. If the "
                                     "answer is not there, say so.", ["knowledge"])
    if name == "planexec":
        return {"nodes": [{"id": "in", "type": "input", "x": 30, "y": 170, "config": {}},
                          _llm_node("plan", 230, 170, m, "You are the planner. Break the task into a short numbered plan. Do not do the work."),
                          _llm_node("exec", 470, 170, m, "You are the executor. Carry out the plan you are given, step by step, using tools."),
                          {"id": "crit", "type": "critic", "x": 710, "y": 170, "config": dict(BLOCKS["critic"]["config"])},
                          {"id": "out", "type": "output", "x": 930, "y": 170, "config": {"post_to": ""}},
                          {"id": "t1", "type": "web_search", "x": 420, "y": 330, "config": {}},
                          {"id": "t2", "type": "python", "x": 560, "y": 330, "config": {}}],
                "edges": [{"from": "in", "to": "plan"}, {"from": "plan", "to": "exec"}, {"from": "exec", "to": "crit"},
                          {"from": "crit", "to": "out"}, {"from": "t1", "to": "exec"}, {"from": "t2", "to": "exec"}]}
    if name == "debate":
        return {"nodes": [{"id": "in", "type": "input", "x": 30, "y": 200, "config": {}},
                          _llm_node("pro", 260, 90, m, "Argue the strongest case FOR. Be concrete."),
                          _llm_node("con", 260, 310, m, "Argue the strongest case AGAINST. Be concrete."),
                          {"id": "judge", "type": "merge", "x": 520, "y": 200,
                           "config": {"instruction": "Weigh both sides and give a verdict with reasons.", "model": m}},
                          {"id": "out", "type": "output", "x": 760, "y": 200, "config": {"post_to": ""}}],
                "edges": [{"from": "in", "to": "pro"}, {"from": "in", "to": "con"}, {"from": "pro", "to": "judge"},
                          {"from": "con", "to": "judge"}, {"from": "judge", "to": "out"}]}
    if name == "triage":
        return {"nodes": [{"id": "in", "type": "input", "x": 30, "y": 200, "config": {}},
                          {"id": "g", "type": "guard", "x": 200, "y": 200, "config": dict(BLOCKS["guard"]["config"])},
                          {"id": "r", "type": "router", "x": 380, "y": 200,
                           "config": {"routes": ["billing", "technical", "other"], "instruction": "Classify the customer's message.", "model": m}},
                          _llm_node("b", 600, 70, m, "You handle billing questions politely and precisely."),
                          _llm_node("t", 600, 200, m, "You are a technical support engineer. Give numbered steps."),
                          _llm_node("o", 600, 330, m, "Answer briefly and offer to connect a human."),
                          {"id": "out", "type": "output", "x": 850, "y": 200, "config": {"post_to": ""}}],
                "edges": [{"from": "in", "to": "g"}, {"from": "g", "to": "r"},
                          {"from": "r", "to": "b", "label": "billing"}, {"from": "r", "to": "t", "label": "technical"},
                          {"from": "r", "to": "o", "label": "other"}, {"from": "b", "to": "out"}, {"from": "t", "to": "out"},
                          {"from": "o", "to": "out"}]}
    if name == "supervisor":
        return simple_agent_graph(m, "You are a supervisor. Split the work, delegate parts to your sub-agents with "
                                     "call_agent, then combine their answers.", ["sub_agent"])
    return simple_agent_graph(m, "You are a helpful assistant.", [])


TEMPLATES = {"blank": "Single agent", "react": "ReAct tool agent (search, read, compute)",
             "rag": "Knowledge-base agent (RAG)", "planexec": "Planner, executor, critic",
             "debate": "Two views, then a verdict", "triage": "Guarded triage router with specialists",
             "supervisor": "Supervisor with sub-agents"}


# ------------------------------------------------------------------ execution
class Execution:
    def __init__(self, person: Person, company_id: int, trace: list, depth: int = 0):
        self.person, self.company_id, self.trace, self.depth = person, company_id, trace, depth
        self.tin = self.tout = 0
        self.cost = 0.0

    def step(self, node: dict, **kw):
        kw = {k: (v[:1500] + "…" if isinstance(v, str) and len(v) > 1500 else v) for k, v in kw.items()}
        self.trace.append({"node": node.get("id"), "type": node.get("type"), "label": node.get("label") or BLOCKS[node["type"]]["label"],
                           "depth": self.depth, **kw})

    def _account(self, r: llm.Reply):
        self.tin += r.input_tokens
        self.tout += r.output_tokens
        self.cost += r.cost

    async def ask(self, model: str, system: str, user: str, task: str) -> str:
        r = await llm.chat(self.person, model or llm.default_model(), system, [{"role": "user", "content": user}], task=task)
        self._account(r)
        return r.text

    async def run_llm(self, node: dict, attached: list[dict], user: str, task: str) -> str:
        cfg = node.get("config") or {}
        model = G.pick_model(cfg.get("model") or None)
        ctx = tools.Ctx(person=self.person, company_id=self.company_id, run_depth=self.depth, trace=self.trace)
        names, extra = [], []
        for a in attached:
            ac = a.get("config") or {}
            if a["type"] == "context" and ac.get("text"):
                extra.append(ac["text"])
                continue
            if a["type"] == "knowledge":
                ctx.kb_ids = [int(k) for k in ac.get("kb_ids") or []]
            if a["type"] == "http":
                ctx.http = ac
            if a["type"] == "sub_agent":
                ctx.sub_agents = [int(b) for b in ac.get("build_ids") or []]
            if a["type"] in TOOL_OF and TOOL_OF[a["type"]] not in names:
                names.append(TOOL_OF[a["type"]])
        system = (cfg.get("system") or "") + ("\n\nContext:\n" + "\n\n".join(extra) if extra else "")
        msgs = [{"role": "user", "content": user}]
        schemas = tools.schemas(names, ctx)
        for i in range(max(1, min(int(cfg.get("max_steps") or 6), 12))):
            t0 = time.monotonic()
            r = await llm.chat(self.person, model, system, msgs, schemas, temperature=cfg.get("temperature"),
                               max_tokens=int(cfg.get("max_tokens") or 2048), task=task)
            self._account(r)
            if not r.tool_calls:
                self.step(node, model=model, output=r.text, tokens=r.input_tokens + r.output_tokens, cost=r.cost,
                          ms=int((time.monotonic() - t0) * 1000))
                return r.text
            msgs.append({"role": "assistant", "content": r.text, "tool_calls": r.tool_calls})
            for c in r.tool_calls:
                t1 = time.monotonic()
                res = await tools.invoke(ctx, c["name"], c["arguments"])
                self.step(node, tool=c["name"], arguments=json.dumps(c["arguments"])[:600], output=res,
                          ms=int((time.monotonic() - t1) * 1000))
                msgs.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": res})
        r = await llm.chat(self.person, model, system + "\n\nYou have used all your tool calls. Answer now with what you have.",
                           msgs, None, max_tokens=int(cfg.get("max_tokens") or 2048), task=task)
        self._account(r)
        self.step(node, model=model, output=r.text, note="tool budget used up")
        return r.text

    async def run(self, graph: dict, text: str, task: str = "other") -> tuple[str, list]:
        errs = validate(graph)
        if errs:
            raise GraphError("; ".join(errs))
        nodes = {n["id"]: n for n in graph["nodes"]}
        flow_in, flow_out, attach = defaultdict(list), defaultdict(list), defaultdict(list)
        for e in graph.get("edges") or []:
            a = nodes[e["from"]]
            if BLOCKS[a["type"]].get("attach"):
                attach[e["to"]].append(a)
            else:
                flow_out[e["from"]].append(e)
                flow_in[e["to"]].append(e)
        flow_nodes = [n for n in nodes.values() if not BLOCKS[n["type"]].get("attach")]
        indeg = {n["id"]: len(flow_in[n["id"]]) for n in flow_nodes}
        q = deque(n["id"] for n in flow_nodes if indeg[n["id"]] == 0)
        order = []
        while q:
            v = q.popleft()
            order.append(v)
            for e in flow_out[v]:
                indeg[e["to"]] -= 1
                if indeg[e["to"]] == 0:
                    q.append(e["to"])
        out, active, outputs = {}, set(), []
        for nid in order:
            n, cfg = nodes[nid], nodes[nid].get("config") or {}
            ins = [(nodes[e["from"]], out[e["from"]]) for e in flow_in[nid] if id(e) in active and e["from"] in out]
            if n["type"] == "input":
                val = text
                self.step(n, output=text)
            elif not ins:
                continue  # an inactive branch
            else:
                joined = ins[0][1] if len(ins) == 1 else "\n\n".join(
                    f"From {s.get('label') or BLOCKS[s['type']]['label']} ({s['id']}):\n{v}" for s, v in ins)
                t = n["type"]
                if t == "llm":
                    val = await self.run_llm(n, attach[nid], joined, task)
                elif t == "guard":
                    val = joined[: int(cfg.get("max_chars") or 20000)]
                    if cfg.get("block_injection", True) and INJECTION.search(val):
                        self.step(n, output="Blocked: the input looks like a prompt-injection attempt")
                        raise G.Blocked(400, "guard_blocked", "The guard blocked this input (possible prompt injection)")
                    if cfg.get("redact_pii", True):
                        for rx, rep in PII:
                            val = rx.sub(rep, val)
                    self.step(n, output=val)
                elif t == "router":
                    routes = [r for r in cfg.get("routes") or [] if r]
                    choice = None
                    if routes:
                        ans = await self.ask(G.pick_model(cfg.get("model") or None),
                                             f"{cfg.get('instruction') or 'Classify the message.'} Reply with exactly one word from this list "
                                             f"and nothing else: {', '.join(routes)}.", joined, task)
                        low = ans.strip().lower()
                        choice = next((r for r in routes if low.startswith(r.lower())), None) or next(
                            (r for r in routes if r.lower() in low), None) or next(
                            (r for r in routes if r.lower() in joined.lower()), routes[-1])
                    val = joined
                    self.step(n, output=f"route: {choice}")
                    for e in flow_out[nid]:
                        if (e.get("label") or "") == choice:
                            active.add(id(e))
                    out[nid] = val
                    continue
                elif t == "merge":
                    if cfg.get("instruction"):
                        val = await self.ask(G.pick_model(cfg.get("model") or None), cfg["instruction"], joined, task)
                    else:
                        val = joined
                    self.step(n, output=val)
                elif t == "critic":
                    verdict = await self.ask(G.pick_model(cfg.get("model") or None),
                                             "You review a draft answer against these criteria: " + (cfg.get("criteria") or "") +
                                             "\nIf the draft meets them, reply with exactly PASS. Otherwise reply with a corrected, "
                                             "complete final answer and nothing else.",
                                             f"Original task:\n{text}\n\nDraft answer:\n{joined}", task)
                    val = joined if verdict.strip().upper().startswith("PASS") else verdict
                    self.step(n, output="passed" if val is joined else "revised", revised=val if val is not joined else "")
                elif t == "output":
                    val = joined
                    outputs.append((n, val))
                    self.step(n, output=val)
                else:
                    val = joined
            out[nid] = val
            if n["type"] != "router":
                for e in flow_out[nid]:
                    active.add(id(e))
        final = "\n\n".join(v for _, v in outputs) if outputs else (out[order[-1]] if order and order[-1] in out else "")
        return final, outputs


def task_for(build: Build) -> str:
    text = f"{build.name} {build.description}".lower()
    for t, words in (("coding", ("code", "developer", "engineer", "bug")), ("support", ("support", "ticket", "customer")),
                     ("research", ("research", "search", "news")), ("summarize", ("summar",)),
                     ("analysis", ("analy", "report", "data")), ("drafting", ("draft", "write", "email"))):
        if any(w in text for w in words):
            return t
    return "other"


def new_run(build_id: int, person: Person, text: str, trigger: str) -> Run:
    with SessionLocal() as db:
        b = db.get(Build, build_id)
        if b is None:
            raise GraphError("Build not found")
        run = Run(build_id=b.id, person_id=person.id, company_id=b.company_id, trigger=trigger, input=text[:20000])
        db.add(run)
        db.commit()
        db.refresh(run)
        db.expunge(run)
        return run


_TASKS: set = set()


def start_run(build_id: int, person: Person, text: str, trigger: str = "test") -> Run:
    """Create the Run now and execute it in the background; poll /api/runs/{id}."""
    import asyncio
    run = new_run(build_id, person, text, trigger)
    t = asyncio.get_running_loop().create_task(run_build(build_id, person, text, trigger, run_id=run.id))
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)
    return run


async def run_build(build_id: int, person: Person, text: str, trigger: str = "test", run_id: int | None = None) -> Run:
    """Run a build end to end and keep a Run record (trace, tokens, cost, status)."""
    from ..integrations import notify
    run = new_run(build_id, person, text, trigger) if run_id is None else None
    with SessionLocal() as db:
        b = db.get(Build, build_id)
        if run is None:
            run = db.get(Run, run_id)
            db.expunge(run)
        db.expunge(b)
    trace: list = []
    ex = Execution(person, b.company_id, trace)
    status, output, error, outputs = "ok", "", "", []
    tok = G.CURRENT_BUILD.set(b.id)
    try:
        if b.kind == "app" and not (b.graph or {}).get("nodes"):
            raise GraphError("This app has no agent attached; its page calls the agent you link to it")
        output, outputs = await ex.run(b.graph or {}, text, task_for(b))
    except G.Blocked as e:
        status, error = "blocked", e.message
    except GraphError as e:
        status, error = "error", str(e)
    except Exception as e:  # noqa: BLE001
        status, error = "error", f"{type(e).__name__}: {e}"
    finally:
        G.CURRENT_BUILD.reset(tok)
    with SessionLocal() as db:
        r = db.get(Run, run.id)
        r.status, r.output, r.error, r.steps = status, output, error[:2000], trace
        r.input_tokens, r.output_tokens, r.cost_usd, r.finished_at = ex.tin, ex.tout, round(ex.cost, 6), utcnow()
        bb = db.get(Build, b.id)
        bb.run_count = (bb.run_count or 0) + 1
        bb.last_run_at = utcnow()
        db.commit()
        db.refresh(r)
        db.expunge(r)
    for n, val in outputs:
        post = (n.get("config") or {}).get("post_to")
        if post:
            await notify.post_company(b.company_id, f"*{b.name}*\n{val}", channels=post)
    if status != "ok":
        await notify.run_failed(b, r)
    return r


async def run_build_inline(build_id: int, person: Person, text: str, depth: int, trace: list) -> str:
    with SessionLocal() as db:
        b = db.get(Build, build_id)
        if b is None or b.company_id != person.company_id and b.visibility != "public":
            return "Error: that agent does not exist or you cannot use it"
        db.expunge(b)
    ex = Execution(person, b.company_id, trace, depth)
    try:
        out, _ = await ex.run(b.graph or {}, text, task_for(b))
        return out or "(no answer)"
    except (GraphError, G.Blocked) as e:
        return f"Error: {getattr(e, 'message', str(e))}"
