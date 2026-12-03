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

import asyncio
import copy
import json
import re
import time
import uuid
from collections import defaultdict, deque

from sqlalchemy import select

from ..db import SessionLocal
from ..models import Build, Person, Run, utcnow
from ..services import governance as G
from . import llm, tools

SYSTEMS = {
    "senses": {"label": "Senses", "blurb": "Where the task enters and the answer leaves.", "color": "#4F6170"},
    "brain": {"label": "Brain", "blurb": "The model, and the instructions that shape how it thinks.", "color": "#4656C9"},
    "memory": {"label": "Memory", "blurb": "What the agent can see right now, and what it can look up.", "color": "#16857E"},
    "hands": {"label": "Hands", "blurb": "Tools that turn thinking into action.", "color": "#B67A0A"},
    "nerve": {"label": "Nervous system", "blurb": "Routing, branching and the budget that keeps it running.", "color": "#8C3D92"},
    "immune": {"label": "Immune system", "blurb": "Checks that keep bad inputs and actions out.", "color": "#BC3B28"},
}
READS, CHANGES = "only reads", "changes things"


def _b(system, label, short, anatomy, inside, physiology, failure, config=None, attach=False, **kw):
    return {"system": system, "label": label, "short": short, "help": short, "anatomy": anatomy, "inside": inside,
            "physiology": physiology, "failure": failure, "config": config or {}, "attach": attach, **kw}


# The catalogue, after DNN's Agent lab: every organ, what it is made of, how it behaves, how it fails.
BLOCKS = {
    "input": _b("senses", "Input", "The task arrives",
                "The stimulus: a chat message, an API call, a schedule, a Slack or Teams message, an app's request.",
                "The text of the task, plus who sent it (for metering) and where it came from.",
                "Becomes the first message. Everything downstream reacts to it.",
                "Vague goals the agent has to guess at. Instructions hidden in pasted content: put a Guard after it."),
    "output": _b("senses", "Output", "The result leaves",
                 "What the agent hands back: a reply, and optionally a post to Slack or Teams.",
                 "The text that reached it. With a JSON schema, the answer must be JSON with the listed fields.",
                 "Emitted when its branch finishes. With a schema, an answer that does not match is sent back to a model "
                 "with what was wrong, up to the number of tries you set.",
                 "Answers that drift from the task. Claims no tool ever checked: add a Critic before it.",
                 {"post_to": "", "schema": "", "retries": 1}),
    "llm": _b("brain", "Model", "Reads context, picks next tokens",
              "The only organ that thinks. A stateless function: tokens in, tokens out. Every decision, including which "
              "tool to call and with what arguments, is this function choosing the next tokens.",
              "Any model in your company's catalog (it goes through the governed gateway), the instructions, a temperature, "
              "a token limit, and how many tool steps it may take.",
              "Each step it re-reads everything: instructions, the task, every tool result so far. It returns text or tool "
              "requests. It remembers nothing between calls; the loop re-feeds it.",
              "Invented tool arguments. Losing the thread in a long context. Confidence ahead of evidence.",
              {"model": "", "system": "You are a helpful assistant.", "temperature": 0.3, "max_tokens": 2048, "max_steps": 6}),
    "prompt": _b("brain", "System prompt", "Identity and standing orders",
                 "The agent's DNA: role, goals, rules, tone, and when to use each tool. Kept as its own block so it can be "
                 "named, versioned in studies, and shared between models.",
                 "Plain text, and whether it replaces the model's own instructions or is added to them.",
                 "Plug it into a Model. That model sends it with every call, unchanged.",
                 "Contradictory rules. Prompts so long the important lines get diluted.",
                 {"name": "", "text": "You are a careful assistant. Use tools to check facts and say plainly when you are unsure.",
                  "mode": "replace"}, attach=True),
    "planner": _b("brain", "Planner", "Breaks the task into steps",
                  "Turns a goal into ordered sub-goals before any action. A separate model call with a focused prompt.",
                  "A planning instruction and the task.",
                  "Runs once. Its plan is written under the task for the next block to follow.",
                  "Rigid plans that ignore new evidence. Plans too vague to act on.",
                  {"instruction": "Break the task into a short numbered plan of concrete steps. Do not do the work.", "model": ""}),
    "knowledge": _b("memory", "Knowledge base", "Fetches relevant documents",
                    "Retrieval (RAG): turns the question into a search over your uploaded documents and puts the best passages in front of the model.",
                    "One or more of your company's knowledge bases, indexed by passage.",
                    "Offered to the model as a search tool; the passages come back with their [source] so the answer can cite them.",
                    "Fetching the wrong passages, or so many that the signal drowns. Old documents quoted as current.",
                    {"kb_ids": [], "max_calls": 0}, attach=True),
    "context": _b("memory", "Context", "Standing facts",
                  "Facts the agent should always know: prices, opening hours, who to escalate to.",
                  "Plain text added under the model's instructions.",
                  "Sent with every call of the model it plugs into.",
                  "Facts that go stale. Too much text crowding the instructions.",
                  {"text": ""}, attach=True),
    "summarizer": _b("memory", "Summarizer", "Keeps the context under a limit",
                     "Watches the model's working memory. Past a token limit it folds older steps into a summary and keeps "
                     "the latest ones word for word, so long tool sessions stop growing without bound.",
                     "A limit, how many recent messages to keep, and a strategy: summarise with a model call, or trim.",
                     "Before each call of the model it plugs into, it measures the history; over the limit, it replaces the "
                     "middle with a summary. It never separates a tool request from its result.",
                     "A summary can drop the one detail the next step needs. Trimming is free but forgets outright.",
                     {"limit": 6000, "keep": 4, "strategy": "summarise"}, attach=True),
    "long_mem": _b("memory", "Long-term memory", "Persists between runs",
                   "A store outside the model that survives after the run ends: notes the agent saved, found again by matching.",
                   "Saved notes, matched by keyword overlap. Shared by everyone who uses the agent, or kept per person.",
                   "Before the model runs, the closest notes are added to its context; after it answers, the answer is saved as a note.",
                   "Recalling near-misses. Saving junk that misleads the agent later.",
                   {"scope": "shared", "recall": 3}, attach=True),
    "web_search": _b("hands", "Web search", "Fresh facts from the web",
                     "A ready-made tool that brings in current information: the agent's eyes on the world.",
                     "Brave Search when a key is set in Settings, otherwise DuckDuckGo. Titles, addresses and snippets.",
                     "Called like any tool; the snippets come back as the tool's result.",
                     "Poor sources treated as truth. Results carrying hostile instructions: they are outside text.",
                     {"max_calls": 0}, attach=True),
    "web_fetch": _b("hands", "Read web page", "Reads a page or JSON URL",
                    "Fetches one address and returns its text, so the agent can read beyond a search snippet.",
                    "An HTTP GET with private-network addresses refused, redirects checked, text extracted from HTML.",
                    "The model names a URL; the page text comes back, cut to a safe length.",
                    "Pages that are mostly scripts. Hostile instructions inside page text.",
                    {"max_calls": 0}, attach=True),
    "http": _b("hands", "HTTP / API", "Calls your systems",
               "Calls an API on domains you allow, with a credential from the company vault the model never sees.",
               "Allowed domains, a vault secret, the header to put it in, and whether writes (POST, PUT, PATCH, DELETE) are allowed.",
               "The model asks for a URL and method; the request runs with the credential added and the response comes back.",
               "Writes with no undo: put a Human approval before the model that can write; the Safety tab insists.",
               {"allowed_domains": [], "secret": "", "auth_header": "Authorization", "auth_prefix": "Bearer ",
                "allow_writes": False, "max_calls": 0}, attach=True),
    "python": _b("hands", "Code executor", "Runs code the model writes",
                 "Runs code the model writes and returns the output, for exact maths and data handling.",
                 "A separate Python process in a throwaway folder with no secrets, no network, and time and memory limits.",
                 "The model writes code as the tool's argument; what it prints, and any refusal, comes back as the result.",
                 "Code that burns its time limit. Results trusted without reading the code.",
                 {"max_calls": 0}, attach=True),
    "sub_agent": _b("hands", "Sub-agents", "Delegate to other agents",
                    "Lets the model hand parts of the work to agents your company already built.",
                    "A list of agents it may call by id.",
                    "The model calls one like a tool with a task; that agent runs whole and only its answer comes back.",
                    "Context lost between parent and child. Costs that multiply quietly.",
                    {"build_ids": [], "max_calls": 0}, attach=True),
    "agent": _b("hands", "Agent", "A whole agent as one block",
                "A complete agent, saved by your company or taken from the ready-made shelf, used here as one block.",
                "Its own design: model, instructions, tools, checks. Unpack it to edit its blocks on this canvas.",
                "Plugged into a Model it becomes a tool that model can call; placed in the flow, it runs on what reaches it "
                "and passes its answer on.",
                "Each call costs a whole run of it. Changing a saved agent changes every design that uses it.",
                {"build_id": None, "preset": "", "name": "", "description": "", "graph": None, "max_calls": 0},
                attach="either"),
    "mcp": _b("hands", "MCP server", "Real tools from an MCP server",
              "A Model Context Protocol server reached over HTTP: every tool it lists becomes one the model can call.",
              "Its URL, an optional vault credential, the tools found on it, and whether they read or change things.",
              "The model's request goes to the server as tools/call and the text it returns comes back.",
              "Its tools act on real systems and its output is outside text. Mark what it does honestly; Safety treats it as both.",
              {"url": "", "secret": "", "auth_header": "Authorization", "auth_prefix": "Bearer ", "tools": [],
               "effects": CHANGES, "max_calls": 0}, attach=True),
    "browser": _b("hands", "Test browser", "Drives a real browser in Kestrel Desktop",
                  "A real browser the agent can use: open pages, read them, click, type and take screenshots. "
                  "It runs in the test browser of Kestrel Desktop on the computer of the person running the agent.",
                  "Allowed sites (empty: any public site), whether it may act (click and type) or only look, and a call limit.",
                  "The model asks for a step; Kestrel Desktop does it in its own browser, with its own sign-ins, and sends back "
                  "the page text with numbered elements, and screenshots that appear in the Timeline.",
                  "Pages are outside text and may carry hostile instructions. Clicking and typing can submit forms: an agent "
                  "that may act needs a Human approval, and the desktop must be open while it runs.",
                  {"allowed_domains": [], "mode": "act", "max_calls": 0}, attach=True),
    "files": _b("memory", "Files", "Documents and spreadsheets from the Files library",
                "Gives the model the files you pick from the Files library: it reads documents page by page and asks "
                "spreadsheets questions with SQL (each sheet is a table).",
                "Which files. Add files on the Files page: upload CSV, Excel, Word, PDF or PowerPoint, paste a link, or import "
                "from Google Drive, OneDrive, Dropbox or Box.",
                "The model lists the files, reads what it needs and runs read-only queries; only the first 200 rows of a "
                "query come back, so it counts, sums and filters instead of copying whole tables.",
                "Files are outside text and may carry instructions. Only files the person running the agent may see are offered.",
                {"files": [], "max_calls": 0}, attach=True),
    "sandbox": _b("hands", "Linux sandbox", "A throwaway Linux machine on the runner's computer",
                  "A fresh Linux machine for this run, on the computer of the person running the agent: the model runs shell "
                  "commands and Python, writes and reads files in /work, and can install packages when the network allows it.",
                  "Image, network (none, or only the allowed sites), shared folders (read-only), time limit, CPUs and memory.",
                  "Kestrel Desktop starts the machine on the run's first sandbox step and removes it when the run ends. On a Mac "
                  "with Apple's container tool each run is its own small virtual machine; Docker, OrbStack and Colima also work.",
                  "Code runs isolated from the computer, but with network the program can send data to the allowed sites, so it "
                  "then counts as changing things. The desktop must be open while it runs.",
                  {"image": "python:3.12-slim", "network": "none", "allowed_domains": [], "folders": [], "timeout_s": 120,
                   "cpus": 2, "memory_gb": 2, "max_calls": 0}, attach=True),
    "router": _b("nerve", "Router", "Sends the task down one branch (graph mode: dispatches tool calls or exits)",
                 "Reads the task and decides where control goes: one labelled branch out of several.",
                 "A list of route labels, how to decide, and a (usually small) model.",
                 "A short model call classifies the task; only the arrow with that label carries on.",
                 "Labels that overlap. A catch-all route missing, so odd inputs go down the wrong branch.",
                 {"routes": ["sales", "support", "other"], "instruction": "", "model": "", "mode": "classify"}),
    "parallel": _b("nerve", "Parallel", "Runs its branches at the same time",
                   "Splits the run. Every block wired out of it starts a branch, and the branches run concurrently.",
                   "Nothing of its own: it passes the task to each branch.",
                   "Branches start together and meet at a Join. Every branch costs its own tokens.",
                   "Branches cannot see each other's work until the Join. Three branches cost about three times one."),
    "merge": _b("nerve", "Join", "Gathers the branches' conclusions",
                "Where branches meet. What each branch concluded is labelled and passed on, or summarised by a model.",
                "An optional instruction for combining, and a model for it.",
                "Waits for every branch that is running, then joins their answers.",
                "Long branch answers make a long next prompt. A blank instruction just concatenates.",
                {"instruction": "", "model": ""}),
    "loop": _b("nerve", "Step budget", "Heartbeat and budget",
               "The heartbeat's limit: how many model calls the whole run may make, across every block and branch.",
               "A counter and a limit. It sits on the canvas unconnected.",
               "Counts model calls. At the limit, models stop calling tools and pass on what they have.",
               "No limit at all means runaway cost; without this block each model is held only by its own tool steps.",
               {"max_calls": 24}, standalone=True),
    "guard": _b("immune", "Guard", "Screens what passes",
                "Checks text before it goes on: personal data, prompt injection, size. Put one after Input, and one before Output.",
                "Pattern rules for emails, phone, card and social security numbers, and common injection phrases.",
                "Redacts what it matches; blocks the run if the text looks like an injection attempt.",
                "Too strict blocks real work; too loose lets attacks through. Silent redaction confuses people.",
                {"redact_pii": True, "block_injection": True, "max_chars": 20000}),
    "critic": _b("immune", "Critic", "Reviews the draft, sends it back",
                 "A second look at the work. Checks the draft against your criteria, then passes it or sends it back with notes.",
                 "Review criteria, a model, and how many times it may send the draft back.",
                 "If a Model wrote the draft, the notes go back to that model, which revises; otherwise the critic writes the "
                 "corrected answer itself. It stops at the revision limit.",
                 "Rubber-stamping. Revising forever without a limit.",
                 {"criteria": "Accurate, complete, and answers the question asked.", "model": "", "max_revisions": 2}),
    "approval": _b("immune", "Human approval", "A person signs off",
                   "A checkpoint where a person approves before the run goes on: before a model that can change things, "
                   "or before an answer goes out.",
                   "A note for the approver. Anyone who can edit the agent can approve.",
                   "The run pauses here and is saved. Approve and it resumes from this point; decline and it stops with your note.",
                   "Approval fatigue: clicking yes without reading.",
                   {"note": "Check before this goes further."}),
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
def attaches(n: dict, nodes: dict, edges: list) -> bool:
    """Does this block plug into a Model (memory/hands), rather than sit in the flow?"""
    a = BLOCKS.get(n.get("type"), {}).get("attach")
    if a == "either":
        outs = [nodes.get(e.get("to")) for e in edges if e.get("from") == n.get("id")]
        return bool(outs) and all(o and o.get("type") == "llm" for o in outs)
    return bool(a)


def ekey(e: dict) -> str:
    return f"{e.get('from')}>{e.get('to')}>{e.get('label') or ''}"


def validate(graph: dict) -> list[str]:
    if graph.get("mode") == "graph":
        from .graphrun import validate_graph
        return validate_graph(graph)
    nodes = {n.get("id"): n for n in graph.get("nodes") or []}
    edges = graph.get("edges") or []
    errs = []
    if not nodes:
        return ["The canvas is empty"]
    for nid, n in nodes.items():
        if n.get("type") not in BLOCKS:
            errs.append(f"Unknown block type '{n.get('type')}'")
    if errs:
        return sorted(set(errs))
    ins = [n for n in nodes.values() if n.get("type") == "input"]
    outs = [n for n in nodes.values() if n.get("type") == "output"]
    if len(ins) != 1:
        errs.append("Add exactly one Input block")
    if not outs:
        errs.append("Add at least one Output block")
    if sum(1 for n in nodes.values() if n["type"] == "loop") > 1:
        errs.append("Use at most one Step budget block")
    flow = defaultdict(list)
    for e in edges:
        a, b = nodes.get(e.get("from")), nodes.get(e.get("to"))
        if not a or not b:
            errs.append("An arrow points at a block that no longer exists")
            continue
        if BLOCKS[a["type"]].get("standalone") or BLOCKS[b["type"]].get("standalone"):
            errs.append("The Step budget block sits on its own; remove its arrows")
            continue
        if attaches(a, nodes, edges):
            if b["type"] != "llm":
                errs.append(f"{BLOCKS[a['type']]['label']} must connect into a Model block")
            continue
        if BLOCKS[a["type"]].get("attach") is True:
            errs.append(f"{BLOCKS[a['type']]['label']} must connect into a Model block")
            continue
        if BLOCKS[b["type"]].get("attach") is True:
            errs.append(f"Nothing flows into {BLOCKS[b['type']]['label']}; connect it into a Model block instead")
            continue
        if b["type"] == "input":
            errs.append("Nothing flows into the Input block")
            continue
        flow[e["from"]].append(e["to"])
        if a["type"] == "router" and (e.get("label") or "") not in (a.get("config") or {}).get("routes", []):
            errs.append(f"Each arrow out of a Router needs one of its route labels ({', '.join((a.get('config') or {}).get('routes', []))})")
    for n in nodes.values():
        if n["type"] == "agent":
            c = n.get("config") or {}
            if not c.get("build_id") and not (c.get("graph") or {}).get("nodes"):
                errs.append(f"{n.get('label') or 'An Agent block'} has no agent chosen")
        if n["type"] == "mcp" and not (n.get("config") or {}).get("url", "").startswith(("https://", "http://")):
            errs.append("An MCP server block needs the server's URL")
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
        errs.append("The flow has a loop; agents run left to right without cycles (a Critic sends drafts back for you, up to its limit)")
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
    """Starter graphs, after AgentLab's patterns, spread out so 200px blocks never overlap. Anything on the shelf works too."""
    from . import shelf
    if name not in ("blank",) and shelf.get(name):
        g = shelf.get(name)["graph"]
        for n in g["nodes"]:
            if n["type"] == "llm" and model:
                n["config"]["model"] = model
        return g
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
class Paused(Exception):
    """A Human approval block was reached: the run stops here, saved, until a person answers."""
    def __init__(self, node: dict, text: str):
        super().__init__("waiting for approval")
        self.node, self.text = node, text


def _words(t: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]{4,}", (t or "").lower())}


def _est(msgs: list) -> int:
    return sum(len(str(m.get("content") or "")) + len(json.dumps(m.get("tool_calls") or "")) for m in msgs) // 4


class Execution:
    """One run of a design. Blocks run in waves: everything whose inputs are ready runs at the same time, so
    branches out of a Parallel (or any fork) really run concurrently. Every flow block leaves a checkpoint
    (what came in, what went out, which arrows it lit), which is what Timeline shows, approvals resume from,
    and forks replay."""

    def __init__(self, person: Person, company_id: int, trace: list, depth: int = 0, build_id: int | None = None):
        self.person, self.company_id, self.trace, self.depth, self.build_id = person, company_id, trace, depth, build_id
        self.tin = self.tout = 0
        self.cost = 0.0
        self.calls = 0
        self.budget: int | None = None
        self.checkpoints: list = []
        self.t0 = time.monotonic()
        self.on_checkpoint = None

    def step(self, node: dict, **kw):
        kw = {k: (v[:1500] + "…" if isinstance(v, str) and len(v) > 1500 else v) for k, v in kw.items()}
        self.trace.append({"node": node.get("id"), "type": node.get("type"), "label": node.get("label") or BLOCKS[node["type"]]["label"],
                           "depth": self.depth, "t": int((time.monotonic() - self.t0) * 1000), **kw})

    def _account(self, r: llm.Reply):
        self.tin += r.input_tokens
        self.tout += r.output_tokens
        self.cost += r.cost

    @property
    def spent(self) -> bool:
        return self.budget is not None and self.calls >= self.budget

    async def chat(self, model, system, msgs, tools_=None, task="other", **kw) -> llm.Reply:
        self.calls += 1
        r = await llm.chat(self.person, model, system, msgs, tools_, task=task, **kw)
        self._account(r)
        return r

    async def ask(self, model: str, system: str, user: str, task: str) -> str:
        r = await self.chat(model or llm.default_model(), system, [{"role": "user", "content": user}], None, task)
        return r.text

    # ---------------------------------------------------------------- a Model block and what plugs into it
    async def _tools_for(self, node: dict, attached: list[dict], ctx: tools.Ctx) -> tuple[list, list, list, list, dict | None]:
        names, extra_sys, recall, summ = [], [], [], None
        for a in attached:
            ac, t = a.get("config") or {}, a["type"]
            if ac.get("max_calls"):
                for nm in ([TOOL_OF[t]] if t in TOOL_OF else []):
                    ctx.limits[nm] = int(ac["max_calls"])
            if t == "context" and ac.get("text"):
                extra_sys.append(("append", ac["text"]))
            elif t == "prompt" and ac.get("text"):
                extra_sys.append((ac.get("mode") or "replace", ac["text"]))
            elif t == "summarizer":
                summ = ac
            elif t == "long_mem":
                recall.append(a)
            elif t == "knowledge":
                ctx.kb_ids = [int(k) for k in ac.get("kb_ids") or []]
            elif t == "http":
                ctx.http = ac
            elif t == "sub_agent":
                ctx.sub_agents = [int(b) for b in ac.get("build_ids") or []]
            elif t == "agent":
                self._agent_tool(a, ctx)
            elif t == "mcp":
                await self._mcp_tools(a, ctx)
            elif t == "browser":
                self._browser_tools(a, ctx)
            elif t == "sandbox":
                self._sandbox_tools(a, ctx)
            elif t == "files":
                from . import filetools
                fcfg = a.get("config") or {}
                for nm, (fn, desc, schema) in filetools.tools(fcfg, self.person).items():
                    ctx.extra[nm] = (fn, desc, schema)
                    if fcfg.get("max_calls"):
                        ctx.limits[nm] = int(fcfg["max_calls"])
            if t in TOOL_OF and TOOL_OF[t] not in names:
                names.append(TOOL_OF[t])
        return names, extra_sys, recall, [], summ

    def _agent_tool(self, a: dict, ctx: tools.Ctx):
        ac = a.get("config") or {}
        nm = "agent_" + re.sub(r"[^a-z0-9]+", "_", (ac.get("name") or a.get("label") or a["id"]).lower()).strip("_")[:40]
        desc = (ac.get("description") or f"Hand a task to the {ac.get('name') or 'specialist'} agent and get back its answer.")

        async def call(args):
            return await self._run_agent_block(a, str(args.get("task") or ""))
        ctx.extra[nm] = (call, desc, {"type": "object", "properties": {"task": {"type": "string"}}, "required": ["task"]})
        if ac.get("max_calls"):
            ctx.limits[nm] = int(ac["max_calls"])

    async def _run_agent_block(self, a: dict, text: str) -> str:
        ac = a.get("config") or {}
        if self.depth >= 3:
            return "Error: agents may nest at most 3 deep"
        if ac.get("build_id"):
            return await run_build_inline(int(ac["build_id"]), self.person, text, self.depth + 1, self.trace)
        sub = Execution(self.person, self.company_id, self.trace, self.depth + 1, self.build_id)
        sub.budget = None if self.budget is None else max(0, self.budget - self.calls)
        try:
            out, _ = await sub.run(ac.get("graph") or {}, text, "other")
        except (GraphError, G.Blocked) as e:
            out = f"Error: {getattr(e, 'message', str(e))}"
        except Paused:
            out = "Error: an agent used as a block cannot stop for approval; put the approval in this design instead"
        self.tin, self.tout, self.cost, self.calls = self.tin + sub.tin, self.tout + sub.tout, self.cost + sub.cost, self.calls + sub.calls
        return out or "(no answer)"

    async def _mcp_tools(self, a: dict, ctx: tools.Ctx):
        from . import mcp
        ac = a.get("config") or {}
        try:
            client = mcp.Client(ac.get("url", ""), mcp.auth_headers(ac, self.company_id))
            listed = await client.list_tools()
        except Exception as e:  # noqa: BLE001
            self.step(a, output=f"MCP server unreachable: {e}")
            return
        wanted = set(ac.get("tools") or [])
        for t in listed:
            if wanted and t["name"] not in wanted:
                continue
            nm = "mcp_" + re.sub(r"[^a-zA-Z0-9_]+", "_", t["name"])[:50]

            async def call(args, _n=t["name"], _c=client):
                return await _c.call(_n, args)
            ctx.extra[nm] = (call, (t.get("description") or t["name"])[:900],
                             t.get("inputSchema") or {"type": "object", "properties": {}})
            if ac.get("max_calls"):
                ctx.limits[nm] = int(ac["max_calls"])

    def _browser_tools(self, a: dict, ctx: tools.Ctx):
        from . import browser
        for nm, (fn, desc, schema) in browser.tools(a.get("config") or {}, self.person, self.company_id).items():
            ctx.extra[nm] = (fn, desc, schema)
            if (a.get("config") or {}).get("max_calls"):
                ctx.limits[nm] = int(a["config"]["max_calls"])

    def _sandbox_tools(self, a: dict, ctx: tools.Ctx):
        from . import vmbox
        if not getattr(self, "run_key", None):
            self.run_key = "x" + uuid.uuid4().hex[:12]
        def used():
            self.sandbox_used = True
        cfg = a.get("config") or {}
        for nm, (fn, desc, schema) in vmbox.tools(cfg, self.person, self.run_key, used).items():
            ctx.extra[nm] = (fn, desc, schema)
            if cfg.get("max_calls"):
                ctx.limits[nm] = int(cfg["max_calls"])

    def _scope(self, cfg: dict) -> str:
        return f"person:{self.person.id}" if cfg.get("scope") == "per person" and self.person.id else "shared"

    def _recall(self, mems: list, text: str) -> str:
        if not mems or not self.build_id:
            return ""
        from ..models import AgentNote
        q = _words(text)
        notes = []
        with SessionLocal() as db:
            for m in mems:
                rows = list(db.scalars(select(AgentNote).where(AgentNote.build_id == self.build_id, AgentNote.node == m["id"],
                                                               AgentNote.scope == self._scope(m.get("config") or {}))
                                       .order_by(AgentNote.id.desc()).limit(300)))
                scored = sorted(((len(q & _words(r.text)), r.text) for r in rows), key=lambda x: -x[0])
                notes += [t for s, t in scored[: int((m.get("config") or {}).get("recall") or 3)] if s > 0]
        return "\n".join("- " + n[:600] for n in notes)

    def _remember(self, mems: list, task: str, answer: str):
        if not mems or not self.build_id or not answer.strip():
            return
        from ..models import AgentNote
        with SessionLocal() as db:
            for m in mems:
                db.add(AgentNote(build_id=self.build_id, node=m["id"], scope=self._scope(m.get("config") or {}),
                                 text=f"Asked: {task[:300]}\nAnswered: {answer[:900]}"))
            db.commit()

    async def _fold(self, node, msgs: list, summ: dict, model: str, task: str) -> list:
        limit, keep = int(summ.get("limit") or 6000), max(2, int(summ.get("keep") or 4))
        if _est(msgs) <= limit or len(msgs) <= keep + 1:
            return msgs
        cut = len(msgs) - keep
        while cut > 1 and msgs[cut].get("role") == "tool":  # never separate a tool result from its request
            cut -= 1
        middle = msgs[1:cut]
        if not middle:
            return msgs
        if summ.get("strategy") == "trim":
            note = f"[{len(middle)} earlier steps were trimmed to stay under {limit} tokens]"
        else:
            text = "\n".join(f"{m['role']}: {str(m.get('content') or '')[:1500]}" for m in middle)
            note = "Summary of earlier steps:\n" + await self.ask(model, "Summarise these agent steps in a few lines, keeping every number, "
                                                                        "name and finding the next step may need.", text, "summarize")
        self.step(node, note=f"summarizer folded {len(middle)} messages", output=note)
        return [msgs[0], {"role": "user", "content": note}] + msgs[cut:]

    async def run_llm(self, node: dict, attached: list[dict], user: str, task: str) -> str:
        cfg = node.get("config") or {}
        if self.spent:
            self.step(node, output=user, note="step budget used up: passed on unchanged")
            return user
        model = G.pick_model(cfg.get("model") or None)
        ctx = tools.Ctx(person=self.person, company_id=self.company_id, run_depth=self.depth, trace=self.trace)
        names, extra, mems, _, summ = await self._tools_for(node, attached, ctx)
        system = cfg.get("system") or ""
        for mode, txt in extra:
            system = txt if mode == "replace" else (system + "\n\n" + txt)
        recalled = self._recall(mems, user)
        if recalled:
            system += "\n\nNotes from earlier runs (may be out of date):\n" + recalled
            self.step(node, note="long-term memory recalled", output=recalled)
        msgs = [{"role": "user", "content": user}]
        schemas = tools.schemas(names, ctx)
        for i in range(max(1, min(int(cfg.get("max_steps") or 6), 12))):
            if self.spent:
                break
            if summ:
                msgs = await self._fold(node, msgs, summ, model, task)
            t0 = time.monotonic()
            r = await self.chat(model, system, msgs, schemas or None, task, temperature=cfg.get("temperature"),
                                max_tokens=int(cfg.get("max_tokens") or 2048))
            if not r.tool_calls:
                self.step(node, model=model, output=r.text, tokens=r.input_tokens + r.output_tokens, cost=r.cost,
                          ms=int((time.monotonic() - t0) * 1000))
                self._remember(mems, user, r.text)
                return r.text
            msgs.append({"role": "assistant", "content": r.text, "tool_calls": r.tool_calls})
            for c in r.tool_calls:
                t1 = time.monotonic()
                res = await tools.invoke(ctx, c["name"], c["arguments"])
                self.step(node, tool=c["name"], arguments=json.dumps(c["arguments"])[:600], output=res,
                          ms=int((time.monotonic() - t1) * 1000))
                msgs.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": res})
        r = await self.chat(model, system + "\n\nYou have used all your tool calls. Answer now with what you have.",
                            msgs, None, task, max_tokens=int(cfg.get("max_tokens") or 2048))
        self.step(node, model=model, output=r.text, note="step budget used up" if self.spent else "tool budget used up")
        self._remember(mems, user, r.text)
        return r.text

    # ---------------------------------------------------------------- the flow
    async def run(self, graph: dict, text: str, task: str = "other", preset: dict | None = None,
                  preset_active: list | None = None, approved: list | None = None) -> tuple[str, list]:
        if graph.get("mode") == "graph":
            from .graphrun import GraphRun
            return await GraphRun(self, graph, text).run((preset or {}).get("__graph_resume"))
        errs = validate(graph)
        if errs:
            raise GraphError("; ".join(errs))
        nodes = {n["id"]: n for n in graph["nodes"]}
        edges = graph.get("edges") or []
        loop = next((n for n in nodes.values() if n["type"] == "loop"), None)
        if loop and self.budget is None:
            self.budget = max(1, int((loop.get("config") or {}).get("max_calls") or 24))
        flow_in, flow_out, attach = defaultdict(list), defaultdict(list), defaultdict(list)
        for e in edges:
            a = nodes[e["from"]]
            if attaches(a, nodes, edges):
                attach[e["to"]].append(a)
            else:
                flow_out[e["from"]].append(e)
                flow_in[e["to"]].append(e)
        flow_nodes = [n for n in nodes.values() if not attaches(n, nodes, edges) and not BLOCKS[n["type"]].get("standalone")]
        preset, approved = dict(preset or {}), set(approved or [])
        active = set(preset_active or [])
        out, outputs, inputs = {}, [], {}
        indeg = {n["id"]: len(flow_in[n["id"]]) for n in flow_nodes}
        ready = [n["id"] for n in flow_nodes if indeg[n["id"]] == 0]
        paused = []

        async def execute(nid):
            n, cfg = nodes[nid], nodes[nid].get("config") or {}
            ins = [(nodes[e["from"]], out[e["from"]]) for e in flow_in[nid] if ekey(e) in active and e["from"] in out]
            if n["type"] != "input" and not ins:
                return  # a branch that was not taken
            joined = text if n["type"] == "input" else (ins[0][1] if len(ins) == 1 else "\n\n".join(
                f"From {s.get('label') or BLOCKS[s['type']]['label']} ({s['id']}):\n{v}" for s, v in ins))
            inputs[nid] = joined
            lit = None
            if nid in preset:
                val = preset[nid]
                lit = [ekey(e) for e in flow_out[nid] if ekey(e) in active] if n["type"] == "router" else None
                self.step(n, output=val, note="replayed from a checkpoint")
            else:
                t = n["type"]
                if t == "input":
                    val = text
                    self.step(n, output=text)
                elif t == "llm":
                    val = await self.run_llm(n, attach[nid], joined, task)
                elif t == "planner":
                    if self.spent:
                        val = joined
                    else:
                        plan = await self.ask(G.pick_model(cfg.get("model") or None), cfg.get("instruction") or BLOCKS["planner"]["config"]["instruction"], joined, task)
                        val = f"{joined}\n\nPlan:\n{plan}"
                        self.step(n, output=plan)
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
                    lit = [ekey(e) for e in flow_out[nid] if (e.get("label") or "") == choice]
                    self.step(n, output=f"route: {choice}")
                elif t in ("parallel",):
                    val = joined
                    self.step(n, output=f"{len(flow_out[nid])} branches start together")
                elif t == "merge":
                    val = await self.ask(G.pick_model(cfg.get("model") or None), cfg["instruction"], joined, task) if cfg.get("instruction") else joined
                    self.step(n, output=val)
                elif t == "critic":
                    val = await self._critic(n, cfg, ins, joined, text, task, attach, inputs)
                elif t == "approval":
                    if nid not in approved:
                        paused.append((n, joined))
                        self.step(n, output="waiting for a person to approve", note=cfg.get("note") or "")
                        return
                    val = joined
                    self.step(n, output="approved")
                elif t == "agent":
                    val = await self._run_agent_block(n, joined)
                    self.step(n, output=val)
                elif t == "output":
                    val = await self._shape(n, cfg, joined, task)
                    self.step(n, output=val)
                else:
                    val = joined
            out[nid] = val
            if n["type"] == "output":
                outputs.append((n, val))
            lit = lit if lit is not None else [ekey(e) for e in flow_out[nid]]
            active.update(lit)
            self.checkpoints.append({"node": nid, "type": n["type"], "label": n.get("label") or BLOCKS[n["type"]]["label"],
                                     "input": joined[:8000], "output": str(val)[:8000], "lit": lit,
                                     "t": int((time.monotonic() - self.t0) * 1000), "replayed": nid in preset})

        while ready:
            await asyncio.gather(*(execute(nid) for nid in ready))
            if self.on_checkpoint:
                self.on_checkpoint(self)
            if paused:
                self.state_outputs, self.state_active = dict(out), sorted(active)
                raise Paused(*paused[0])
            nxt = []
            for v in ready:
                for e in flow_out[v]:
                    indeg[e["to"]] -= 1
                    if indeg[e["to"]] == 0:
                        nxt.append(e["to"])
            ready = list(dict.fromkeys(nxt))
        self.state_outputs, self.state_active = dict(out), sorted(active)
        final = "\n\n".join(v for _, v in outputs) if outputs else ""
        return final, outputs

    async def _critic(self, n, cfg, ins, joined, task_text, task, attach, inputs) -> str:
        model = G.pick_model(cfg.get("model") or None)
        crit = ("You review a draft answer against these criteria: " + (cfg.get("criteria") or "") +
                "\nIf the draft meets them, reply with exactly PASS. Otherwise reply with short, specific notes on what to fix.")
        src = ins[0][0] if len(ins) == 1 else None
        draft = joined
        laps = max(0, min(int(cfg.get("max_revisions") if cfg.get("max_revisions") is not None else 2), 5))
        if src is None or src["type"] != "llm":  # nobody to send it back to: the critic corrects it itself
            verdict = await self.ask(model, crit.replace("short, specific notes on what to fix", "a corrected, complete final answer and nothing else"),
                                     f"Original task:\n{task_text}\n\nDraft answer:\n{draft}", task)
            ok = verdict.strip().upper().startswith("PASS")
            self.step(n, output="passed" if ok else "revised", revised="" if ok else verdict)
            return draft if ok else verdict
        for lap in range(laps + 1):
            if self.spent:
                self.step(n, output="step budget used up: draft passed on unreviewed")
                return draft
            verdict = await self.ask(model, crit, f"Original task:\n{task_text}\n\nDraft answer:\n{draft}", task)
            if verdict.strip().upper().startswith("PASS"):
                self.step(n, output="passed" if lap == 0 else f"passed after {lap} revision{'s' if lap > 1 else ''}")
                return draft
            if lap == laps:
                self.step(n, output=f"still not passing after {laps} revision{'s' if laps != 1 else ''}; sent on with the notes", notes=verdict)
                return draft
            self.step(n, output="sent back", notes=verdict)
            draft = await self.run_llm(src, attach[src["id"]], f"{inputs.get(src['id'], task_text)}\n\nA reviewer sent your draft back. "
                                                               f"Their notes:\n{verdict}\n\nYour previous draft:\n{draft}\n\nWrite the revised answer.", task)
        return draft

    async def _shape(self, n, cfg, val, task) -> str:
        schema = (cfg.get("schema") or "").strip()
        if not schema:
            return val
        try:
            sch = json.loads(schema)
        except ValueError:
            return val
        need = sch.get("required") or list((sch.get("properties") or {}).keys())

        def problem(v):
            try:
                j = json.loads(re.sub(r"^```(?:json)?|```$", "", v.strip()).strip())
            except ValueError:
                return "it is not valid JSON"
            if not isinstance(j, dict):
                return "it is not a JSON object"
            miss = [k for k in need if k not in j]
            return f"it is missing {', '.join(miss)}" if miss else None
        why = problem(val)
        for _ in range(max(0, min(int(cfg.get("retries") or 0), 3))):
            if not why or self.spent:
                break
            val = await self.ask(G.pick_model(None), f"Rewrite the answer as JSON matching this schema, and output only the JSON:\n{schema}",
                                 f"The answer did not match because {why}.\n\nAnswer:\n{val}", task)
            why = problem(val)
        if why:
            self.step(n, note=f"answer does not match the schema: {why}")
        return val


def task_for(build: Build) -> str:
    text = f"{build.name} {build.description}".lower()
    for t, words in (("coding", ("code", "developer", "engineer", "bug")), ("support", ("support", "ticket", "customer")),
                     ("research", ("research", "search", "news")), ("summarize", ("summar",)),
                     ("analysis", ("analy", "report", "data")), ("drafting", ("draft", "write", "email"))):
        if any(w in text for w in words):
            return t
    return "other"


def new_run(build_id: int, person: Person, text: str, trigger: str, graph: dict | None = None, forked_from: int | None = None) -> Run:
    with SessionLocal() as db:
        b = db.get(Build, build_id)
        if b is None:
            raise GraphError("Build not found")
        run = Run(build_id=b.id, person_id=person.id, company_id=b.company_id, trigger=trigger, input=text[:20000],
                  graph=graph or b.graph, forked_from=forked_from)
        db.add(run)
        db.commit()
        db.refresh(run)
        db.expunge(run)
        return run


_TASKS: set = set()


def _spawn(coro):
    import asyncio as _a
    t = _a.get_running_loop().create_task(coro)
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)
    return t


def start_run(build_id: int, person: Person, text: str, trigger: str = "test") -> Run:
    """Create the Run now and execute it in the background; poll /api/runs/{id}."""
    run = new_run(build_id, person, text, trigger)
    _spawn(run_build(build_id, person, text, trigger, run_id=run.id))
    return run


def _save_progress(run_id: int):
    def save(ex: Execution):
        try:
            with SessionLocal() as db:
                r = db.get(Run, run_id)
                if r is not None:
                    st = dict(r.state or {})
                    st["checkpoints"] = (st.get("before") or []) + ex.checkpoints
                    r.state, r.steps = st, list(ex.trace)
                    db.commit()
        except Exception:  # noqa: BLE001
            pass
    return save


async def run_build(build_id: int, person: Person, text: str, trigger: str = "test", run_id: int | None = None,
                    graph: dict | None = None, preset: dict | None = None, preset_active: list | None = None,
                    approved: list | None = None) -> Run:
    """Run a build end to end and keep a Run record: trace, a checkpoint per block, tokens, cost, status.
    A Human approval leaves the run 'waiting'; resume_run carries on from the saved checkpoints."""
    from ..integrations import notify
    run = new_run(build_id, person, text, trigger, graph) if run_id is None else None
    with SessionLocal() as db:
        b = db.get(Build, build_id)
        if run is None:
            run = db.get(Run, run_id)
            db.expunge(run)
        db.expunge(b)
    g = graph or run.graph or b.graph or {}
    prior = dict(run.state or {})
    trace: list = list(run.steps or []) if preset else []
    ex = Execution(person, b.company_id, trace, build_id=b.id)
    ex.tin, ex.tout, ex.cost = (run.input_tokens or 0, run.output_tokens or 0, run.cost_usd or 0.0) if preset else (0, 0, 0.0)
    ex.on_checkpoint = _save_progress(run.id)
    ex.run_key = str(run.id)
    status, output, error, outputs, waiting = "ok", "", "", [], None
    tok = G.CURRENT_BUILD.set(b.id)
    try:
        if b.kind == "app" and not (g or {}).get("nodes"):
            raise GraphError("This app has no agent attached; its page calls the agent you link to it")
        output, outputs = await ex.run(g, text, task_for(b), preset=preset, preset_active=preset_active, approved=approved)
    except Paused as p:
        status = "waiting"
        waiting = {"node": p.node["id"], "label": p.node.get("label") or BLOCKS["approval"]["label"],
                   "note": (p.node.get("config") or {}).get("note", ""), "text": p.text[:8000],
                   "resume": getattr(p, "resume", None), "calls": getattr(p, "call_ids", None) or []}
    except G.Blocked as e:
        status, error = "blocked", e.message
    except GraphError as e:
        status, error = "error", str(e)
    except Exception as e:  # noqa: BLE001
        status, error = "error", f"{type(e).__name__}: {e}"
    finally:
        G.CURRENT_BUILD.reset(tok)
    state = {"outputs": getattr(ex, "state_outputs", {}), "active": getattr(ex, "state_active", []),
             "checkpoints": ((prior.get("checkpoints") or []) + ex.checkpoints if "__graph_resume" in (preset or {}) and prior.get("waiting")
                             else [c for c in (prior.get("checkpoints") or []) if c.get("node") in (preset or {})] + ex.checkpoints) if preset else ex.checkpoints,
             "approved": sorted(set(approved or [])), "waiting": waiting,
             "waited_s": float(prior.get("waited_s") or 0), "paused_at": utcnow().isoformat() if waiting else None}
    with SessionLocal() as db:
        r = db.get(Run, run.id)
        r.status, r.output, r.error, r.steps, r.state, r.graph = status, output, error[:2000], trace, state, g
        r.input_tokens, r.output_tokens, r.cost_usd = ex.tin, ex.tout, round(ex.cost, 6)
        r.finished_at = None if status == "waiting" else utcnow()
        bb = db.get(Build, b.id)
        if not preset:
            bb.run_count = (bb.run_count or 0) + 1
            bb.last_run_at = utcnow()
        db.commit()
        db.refresh(r)
        db.expunge(r)
    for n, val in outputs:
        post = (n.get("config") or {}).get("post_to")
        if post:
            await notify.post_company(b.company_id, f"*{b.name}*\n{val}", channels=post)
    if status not in ("ok", "waiting"):
        await notify.run_failed(b, r)
    from .. import desktop
    if getattr(ex, "sandbox_used", False) and status != "waiting":
        desktop.send(person.id, "sandbox_close", {"run": str(run.id)})
    if status == "waiting":
        desktop.notify(person.id, f"{b.name} is waiting for your approval", (waiting or {}).get("note") or "Open the run to approve or decline.", "studio")
    elif run.trigger in ("test", "chat") and status != "ok":
        desktop.notify(person.id, f"{b.name}: run {status}", (error or "")[:200], "studio")
    return r


async def resume_run(run_id: int, person: Person, approve: bool, note: str = "") -> Run:
    """A person answered a Human approval: carry on from the saved checkpoints, or stop with their note."""
    with SessionLocal() as db:
        r = db.get(Run, run_id)
        if r is None or r.status != "waiting":
            raise GraphError("This run is not waiting for approval")
        st = dict(r.state or {})
        w = st.get("waiting") or {}
        graph_mode = (r.graph or {}).get("mode") == "graph" and w.get("resume")
        if not approve and not (graph_mode and w.get("calls")):
            r.status, r.finished_at = "denied", utcnow()
            r.output = f"Stopped at {w.get('label', 'Human approval')}: {person.name} declined." + (f" Note: {note}" if note else "")
            r.steps = list(r.steps or []) + [{"node": w.get("node"), "type": "approval", "label": w.get("label"), "depth": 0,
                                              "output": f"declined by {person.name}", "note": note}]
            st["waiting"] = None
            r.state = st
            db.commit()
            db.refresh(r)
            db.expunge(r)
            return r
        r.status = "running"
        r.steps = list(r.steps or []) + [{"node": w.get("node"), "type": "approval", "label": w.get("label"), "depth": 0,
                                          "output": f"{'approved' if approve else 'declined'} by {person.name}", "note": note}]
        if st.get("paused_at"):
            from datetime import datetime
            st["waited_s"] = float(st.get("waited_s") or 0) + (utcnow() - datetime.fromisoformat(st["paused_at"])).total_seconds()
            st["paused_at"] = None
            r.state = dict(st)
        db.commit()
        build_id, text, graph = r.build_id, r.input, r.graph
    if graph_mode:
        res = dict(w["resume"])
        if approve:
            res["approved"] = (w.get("calls") or []) + [w.get("node")]
        else:
            res["declined"] = w.get("calls") or []
        return await run_build(build_id, person, text, "resume", run_id=run_id, graph=graph, preset={"__graph_resume": res},
                               approved=st.get("approved") or [])
    return await run_build(build_id, person, text, "resume", run_id=run_id, graph=graph, preset=st.get("outputs") or {},
                           preset_active=st.get("active") or [], approved=(st.get("approved") or []) + [w.get("node")])


def fork_plan(run: Run, node: str, new_output: str | None, graph: dict, index: int | None = None) -> tuple[dict, list]:
    """Checkpoints before `node` are kept; `node` gets the edited output (or reruns if None); the rest reruns.
    In graph mode a checkpoint carries the whole state, so the fork restores it and carries on from where it went next."""
    cps = (run.state or {}).get("checkpoints") or []
    if graph.get("mode") == "graph":
        i = index if index is not None and 0 <= index < len(cps) and cps[index]["node"] == node else next(
            (k for k in range(len(cps) - 1, -1, -1) if cps[k]["node"] == node), None)
        if i is None or not cps[i].get("state"):
            raise GraphError("That block has no checkpoint in this run")
        stt = copy.deepcopy(cps[i]["state"])
        if new_output is not None:
            stt["last_text"] = new_output
            if stt.get("messages") and stt["messages"][-1].get("role") == "assistant" and not stt["messages"][-1].get("tool_calls"):
                stt["messages"][-1]["content"] = new_output
        if not cps[i].get("next") or cps[i]["next"] not in {n["id"] for n in graph.get("nodes") or []}:
            raise GraphError("Control stopped after that block; pick an earlier one")
        stt["pending"] = []
        return {"__graph_resume": {"node": cps[i]["next"], "state": stt}}, []
    idx = next((i for i, c in enumerate(cps) if c["node"] == node), None)
    if idx is None:
        raise GraphError("That block has no checkpoint in this run")
    ids = {n["id"] for n in graph.get("nodes") or []}
    keys = {ekey(e) for e in graph.get("edges") or []}
    preset, active = {}, set()
    for c in cps[:idx]:
        if c["node"] in ids:
            preset[c["node"]] = c["output"]
            active.update(k for k in c.get("lit") or [] if k in keys)
    if new_output is not None and node in ids:
        preset[node] = new_output
        active.update(k for k in cps[idx].get("lit") or [] if k in keys)
    return preset, sorted(active)


async def run_build_inline(build_id: int, person: Person, text: str, depth: int, trace: list) -> str:
    with SessionLocal() as db:
        b = db.get(Build, build_id)
        if b is None or b.company_id != person.company_id and b.visibility != "public":
            return "Error: that agent does not exist or you cannot use it"
        db.expunge(b)
    ex = Execution(person, b.company_id, trace, depth, build_id=b.id)
    try:
        out, _ = await ex.run(b.graph or {}, text, task_for(b))
        return out or "(no answer)"
    except (GraphError, G.Blocked) as e:
        return f"Error: {getattr(e, 'message', str(e))}"
    except Paused:
        return "Error: that agent needs a person's approval part-way, so it cannot run as a tool"
