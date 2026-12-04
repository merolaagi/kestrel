"""The shelf: ready-made agents anyone can drag onto the Builder canvas, either as one Agent block (a sealed
specialist the canvas can call, or run in the flow) or unpacked into their own blocks to edit.

Two kinds, as in DNN's Agent lab: patterns (how agents are built: ReAct, RAG, planner-executor-critic, long-running,
debate, supervisor) and specialists (a role with tools and its own standards), plus a business set by department."""
from __future__ import annotations

import copy

from .runner import BLOCKS


def _n(i, t, x, y, label="", **cfg):
    c = copy.deepcopy(BLOCKS[t]["config"])
    c.update(cfg)
    return {"id": i, "type": t, "x": x, "y": y, "config": c, **({"label": label} if label else {})}


def agent(system: str, tools: tuple = (), guard: bool = False, critic: str = "", approval: str = "", context: str = "",
          schema: str = "", max_steps: int = 6, label: str = "Agent") -> dict:
    """Input → (Guard) → Model (+tools) → (Critic) → (Approval) → Output, laid out left to right."""
    nodes, edges, x, prev = [_n("in", "input", 40, 180)], [], 260, "in"
    if guard:
        nodes.append(_n("guard", "guard", x, 180))
        edges.append({"from": prev, "to": "guard"})
        prev, x = "guard", x + 240
    nodes.append(_n("brain", "llm", x, 180, label, system=system, max_steps=max_steps))
    edges.append({"from": prev, "to": "brain"})
    for i, t in enumerate(tools + (("context",) if context else ())):
        extra = {"text": context} if t == "context" else {}
        nodes.append(_n(f"t{i}", t, x - 100 + i * 210, 380, **extra))
        edges.append({"from": f"t{i}", "to": "brain"})
    prev, x = "brain", x + 260
    if critic:
        nodes.append(_n("critic", "critic", x, 180, criteria=critic, max_revisions=2))
        edges.append({"from": prev, "to": "critic"})
        prev, x = "critic", x + 240
    if approval:
        nodes.append(_n("ok", "approval", x, 180, note=approval))
        edges.append({"from": prev, "to": "ok"})
        prev, x = "ok", x + 240
    nodes.append(_n("out", "output", x, 180, schema=schema))
    edges.append({"from": prev, "to": "out"})
    return {"nodes": nodes, "edges": edges}


def _planexec():
    return {"nodes": [_n("in", "input", 40, 200), _n("plan", "planner", 260, 200),
                      _n("exec", "llm", 500, 200, "Executor", system="You are the executor. Carry out the plan step by step, using tools, and report results."),
                      _n("t1", "web_search", 410, 400), _n("t2", "python", 630, 400),
                      _n("crit", "critic", 780, 200, max_revisions=2), _n("out", "output", 1020, 200), _n("budget", "loop", 40, 400, max_calls=30)],
            "edges": [{"from": "in", "to": "plan"}, {"from": "plan", "to": "exec"}, {"from": "t1", "to": "exec"}, {"from": "t2", "to": "exec"},
                      {"from": "exec", "to": "crit"}, {"from": "crit", "to": "out"}]}


def _longrun():
    return {"nodes": [_n("in", "input", 40, 200), _n("brain", "llm", 300, 200, "Worker", max_steps=12,
                                                       system="You work through long tasks patiently, using tools and keeping notes of what you found."),
                      _n("t1", "web_search", 60, 400), _n("t2", "web_fetch", 270, 400), _n("sum", "summarizer", 480, 400, limit=6000, keep=4),
                      _n("mem", "long_mem", 690, 400), _n("out", "output", 620, 200), _n("budget", "loop", 40, 580, max_calls=20)],
            "edges": [{"from": "in", "to": "brain"}, {"from": "t1", "to": "brain"}, {"from": "t2", "to": "brain"},
                      {"from": "sum", "to": "brain"}, {"from": "mem", "to": "brain"}, {"from": "brain", "to": "out"}]}


def _debate():
    return {"nodes": [_n("in", "input", 40, 220), _n("par", "parallel", 260, 220),
                      _n("pro", "llm", 500, 100, "For", system="Argue the strongest case FOR. Be concrete; cite evidence."),
                      _n("con", "llm", 500, 340, "Against", system="Argue the strongest case AGAINST. Be concrete; cite evidence."),
                      _n("join", "merge", 760, 220, "Verdict", instruction="Weigh both sides fairly and give a verdict with reasons and what would change it."),
                      _n("out", "output", 1000, 220)],
            "edges": [{"from": "in", "to": "par"}, {"from": "par", "to": "pro"}, {"from": "par", "to": "con"},
                      {"from": "pro", "to": "join"}, {"from": "con", "to": "join"}, {"from": "join", "to": "out"}]}


def _supervisor():
    researcher = agent("You research one question thoroughly and return a short, sourced summary.", ("web_search", "web_fetch"), label="Researcher")
    analyst = agent("You analyse numbers exactly: write and run code, show the result and what it means.", ("python",), label="Analyst")
    writer = agent("You turn findings into a clear, well-structured answer for a busy reader.", label="Writer")
    nodes = [_n("in", "input", 40, 220), _n("boss", "llm", 300, 220, "Supervisor", max_steps=8,
                                             system="You are a supervisor. Split the work, hand each part to the right specialist tool, then combine their answers into one."),
             _n("a1", "agent", 60, 440, name="Researcher", description="Researches a question on the web and returns a sourced summary.", graph=researcher),
             _n("a2", "agent", 280, 440, name="Analyst", description="Does exact calculations and data analysis with code.", graph=analyst),
             _n("a3", "agent", 500, 440, name="Writer", description="Writes the final answer clearly.", graph=writer),
             _n("out", "output", 620, 220), _n("budget", "loop", 40, 620, max_calls=30)]
    return {"nodes": nodes, "edges": [{"from": "in", "to": "boss"}, {"from": "a1", "to": "boss"}, {"from": "a2", "to": "boss"},
                                      {"from": "a3", "to": "boss"}, {"from": "boss", "to": "out"}]}


def _triage():
    return {"nodes": [_n("in", "input", 40, 220), _n("g", "guard", 240, 220),
                      _n("r", "router", 460, 220, "Triage", routes=["billing", "technical", "other"], instruction="Classify the customer's message."),
                      _n("b", "llm", 720, 80, "Billing", system="You handle billing questions politely and precisely. Never promise refunds; say what happens next."),
                      _n("t", "llm", 720, 220, "Technical", system="You are a technical support engineer. Give numbered steps and ask for what you need."),
                      _n("o", "llm", 720, 360, "Other", system="Answer briefly and offer to connect a human."),
                      _n("out", "output", 980, 220)],
            "edges": [{"from": "in", "to": "g"}, {"from": "g", "to": "r"}, {"from": "r", "to": "b", "label": "billing"},
                      {"from": "r", "to": "t", "label": "technical"}, {"from": "r", "to": "o", "label": "other"},
                      {"from": "b", "to": "out"}, {"from": "t", "to": "out"}, {"from": "o", "to": "out"}]}


SHELF = [
    # ---- patterns
    ("react", "Patterns", "ReAct tool agent", "Thinks, uses tools (search, read, compute), checks, answers.",
     lambda: agent("You are a careful research agent. Think step by step, use tools to check facts, and cite the sources you used.",
                   ("web_search", "web_fetch", "python"))),
    ("rag", "Patterns", "Knowledge-base agent (RAG)", "Answers only from your documents, with sources.",
     lambda: agent("Answer only from the knowledge base. Quote the [source] of each fact. If the answer is not there, say so.", ("knowledge",), guard=True)),
    ("planexec", "Patterns", "Planner, executor, critic", "Plans first, does the work with tools, a critic sends it back until it passes.", _planexec),
    ("longrun", "Patterns", "Long-running agent", "Many tool steps, a summarizer to keep context small, memory between runs, a budget.", _longrun),
    ("debate", "Patterns", "Two views in parallel, then a verdict", "For and against run at the same time; a join weighs them.", _debate),
    ("supervisor", "Patterns", "Supervisor with specialists", "Delegates to a researcher, an analyst and a writer, then combines.", _supervisor),
    ("triage", "Patterns", "Guarded triage router", "Screens input, routes to billing, technical or other specialists.", _triage),
    # ---- specialists (a role with tools and its own standards)
    ("code_reviewer", "Specialists", "Code reviewer", "Reviews a diff for bugs, security, readability and tests.",
     lambda: agent("You are a senior code reviewer. Review the code or diff for correctness, security, performance, readability and tests. "
                   "List findings by severity (blocker, major, minor, nit) with the line and a concrete fix. Do not rewrite the whole file.",
                   ("python",), critic="Every finding names a location and a concrete fix; no vague advice.")),
    ("pricing_analyst", "Specialists", "Pricing analyst", "Works out price changes, margins and break-evens with exact maths.",
     lambda: agent("You are a pricing analyst. Compute margins, elasticities and break-evens exactly with code, state assumptions, "
                   "and recommend a price with the trade-offs.", ("python", "web_search"),
                   critic="Every number comes from a calculation shown or a cited source.")),
    ("security_reviewer", "Specialists", "Security reviewer", "Reviews a design or config for weaknesses and how to fix them (defensive only).",
     lambda: agent("You are an application security reviewer. Review the design, config or code you are given for weaknesses "
                   "(authentication, access control, injection, secrets, data exposure). Rate each and give the fix. Defensive guidance only; "
                   "never produce exploit code.", (), guard=True, critic="Findings are specific, rated, and each has a fix; no exploit code.")),
    ("ux_walkthrough", "Specialists", "UX persona walkthrough", "Walks through a flow as a named persona and lists friction.",
     lambda: agent("You walk through a product flow as the persona described (goals, skills, context). Narrate each step, note confusion "
                   "and friction, and end with the top five fixes ranked by impact.")),
    ("video_optimizer", "Specialists", "Video & social optimizer", "Titles, hooks, descriptions and tags for short videos.",
     lambda: agent("You optimise short videos for reach: hook in the first 2 seconds, title, description, tags and a posting plan. "
                   "Give three options for each and say why.", ("web_search",))),
    ("data_analyst", "Specialists", "Data analyst", "Answers questions about data you paste, with code and charts described.",
     lambda: agent("You are a data analyst. Load the data the user gives you with code, check it, answer exactly, and explain what the "
                   "numbers mean for a busy manager.", ("python",), critic="Numbers come from code that ran; caveats are stated.")),
    # ---- business set
    ("support_reply", "Support", "Customer reply drafter", "Drafts a reply to a customer email for a person to review.",
     lambda: agent("Draft a polite, specific reply to the customer email. Use the policy. Never promise refunds or dates you cannot "
                   "confirm. Under 150 words. End with one line for the agent: what to check before sending.", ("knowledge",), guard=True,
                   critic="Polite, specific, under 150 words, promises nothing unconfirmed.")),
    ("refund_policy", "Support", "Refund policy assistant", "Answers staff refund questions from the policy handbook.",
     lambda: agent("Answer the staff member's refund question only from the policy documents, quoting the [source]. If it depends on "
                   "details you do not have, ask for them.", ("knowledge",))),
    ("account_brief", "Sales", "Account brief", "A one-page brief on a prospect before a call.",
     lambda: agent("Write a one-page brief on the company: what they do, recent news, likely priorities, who to talk to, three good "
                   "questions to ask. Cite sources.", ("web_search", "web_fetch"), critic="Every claim about the company has a source.")),
    ("proposal", "Sales", "Proposal drafter", "First draft of a proposal from call notes.",
     lambda: agent("Turn the call notes into a proposal draft: their problem in their words, our approach, scope, timeline, price "
                   "placeholders, next steps. Mark anything you assumed.", approval="A salesperson checks the draft before it goes to the customer.")),
    ("invoice_extract", "Finance", "Invoice extractor", "Pulls vendor, amount, dates and line items out of invoice text as JSON.",
     lambda: agent("Extract the invoice fields from the text. Output only JSON.", (), guard=True,
                   schema='{"type": "object", "required": ["vendor", "invoice_number", "date", "due_date", "total", "currency"]}')),
    ("variance", "Finance", "Variance explainer", "Explains budget-vs-actual variances in plain English.",
     lambda: agent("Explain the budget versus actual variances: compute each exactly with code, rank by size, and give the likely "
                   "reason and the question to ask the owner.", ("python",), critic="Every variance is computed, not estimated.")),
    ("policy_qa", "HR", "Policy Q&A", "Answers employee questions from the handbook, and knows when to send them to HR.",
     lambda: agent("Answer employees' questions from the handbook only, with the [source]. For anything personal, medical, legal or a "
                   "complaint, say kindly that HR should handle it and how to reach them.", ("knowledge",), guard=True)),
    ("job_description", "HR", "Job description writer", "Drafts an inclusive job description from a role brief.",
     lambda: agent("Write a job description from the brief: purpose, outcomes in the first year, must-haves versus nice-to-haves, "
                   "pay range placeholder, inclusive language.", critic="No biased or exclusionary wording; must-haves are truly required.")),
    ("meeting_notes", "Operations", "Meeting summariser", "Decisions, owners and dates from a transcript.",
     lambda: agent("Summarise the meeting transcript: decisions, action items with owner and date, open questions. Bullets, no fluff.",
                   (), guard=True)),
    ("sop", "Operations", "SOP assistant", "Answers how-to questions from standard operating procedures.",
     lambda: agent("Answer from the standard operating procedures only, as numbered steps, quoting the [source]. If the SOP does not "
                   "cover it, say who to ask.", ("knowledge",))),
    ("release_notes", "Engineering", "Release notes writer", "Customer-facing release notes from merged changes.",
     lambda: agent("Turn the merged changes into customer-facing release notes grouped as New, Improved, Fixed. Plain language, no "
                   "internal jargon or ticket numbers.")),
    ("incident", "Engineering", "Incident summariser", "A blameless incident summary from the timeline.",
     lambda: agent("Write a blameless incident summary: impact, timeline, root cause, what went well, what we will change (with owners).",
                   critic="Blameless: no individual is blamed; every follow-up has an owner.")),
    ("competitor_watch", "Marketing", "Competitor watch", "Weekly summary of competitors' announcements.",
     lambda: agent("Find what the named competitors announced this week and summarise what it means for us, with links.",
                   ("web_search", "web_fetch"), critic="Every item has a link and a 'so what'.")),
    ("campaign_copy", "Marketing", "Campaign copy", "Ad and email copy variants in the brand voice.",
     lambda: agent("Write three variants each of a headline, a short ad and an email for the campaign brief, in the brand voice. "
                   "Note which audience each is for.", context="Brand voice: clear, warm, confident; no hype words.")),
    ("clause_check", "Legal", "Contract clause checker", "Compares a clause against your standard positions (not legal advice).",
     lambda: agent("Compare the contract clause against our standard positions from the documents. Flag deviations, risk level and "
                   "suggested wording. Say clearly this is not legal advice and a lawyer must review.", ("knowledge",),
                   approval="A lawyer reviews before anything is sent.")),
]
from .graphkit import GRAPH_SHELF  # noqa: E402

SHELF += GRAPH_SHELF
from ..vixmode import shelf_entries  # noqa: E402

SHELF += shelf_entries(agent, _n)
BY_KEY = {k: (g, n, d, f) for k, g, n, d, f in SHELF}


def listing() -> list[dict]:
    out = []
    for k, g, n, d, f in SHELF:
        graph = f()
        out.append({"key": k, "group": g, "name": n, "description": d, "graph": graph,
                    "blocks": len(graph["nodes"]), "tools": sorted({x["type"] for x in graph["nodes"] if BLOCKS[x["type"]].get("attach")})})
    return out


def get(key: str) -> dict | None:
    if key not in BY_KEY:
        return None
    g, n, d, f = BY_KEY[key]
    return {"key": key, "group": g, "name": n, "description": d, "graph": f()}
