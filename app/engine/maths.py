"""The Maths tab, after DNN's Agent lab: the equation behind a block (or the whole agent), its symbols, this
design's numbers worked through, and what the maths leaves free."""
from __future__ import annotations

import math

from .runner import BLOCKS, attaches
from .safety import most_calls


def _t(text) -> int:
    return max(1, -(-len(str(text or "")) // 4))


def _n(v) -> str:
    return f"{int(v):,}"


def _ctx(graph: dict) -> dict:
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    by = {n["id"]: n for n in nodes}
    tools = {}
    for e in edges:
        a, b = by.get(e.get("from")), by.get(e.get("to"))
        if a and b and attaches(a, by, edges):
            tools.setdefault(b["id"], []).append(a)
    loop = next((n for n in nodes if n["type"] == "loop"), None)
    return {"by": by, "tools": tools, "budget": int((loop.get("config") or {}).get("max_calls") or 24) if loop else None,
            "most": most_calls(graph)}


def _llm(n, c, g):
    p = n.get("config") or {}
    T = float(p.get("temperature") if p.get("temperature") is not None else 0.3)
    N = int(p.get("max_steps") or 6)
    S = _t(p.get("system"))
    ratio = f"{math.exp(1 / T):,.1f} : 1" if T > 0 else "∞ : 1 (greedy)"
    tl = c["tools"].get(n["id"], [])
    return {"title": "Next-token sampling, called in a loop",
            "equation": "r_k ~ π_θ(· | S, H_k),   P(tᵢ) = exp(zᵢ / T) / Σⱼ exp(zⱼ / T)",
            "shape": f"T = {T:g},  at most {_n(p.get('max_tokens') or 2048)} tokens out per call,  model {p.get('model') or 'the default'}",
            "symbols": [("π_θ", "the network; θ, its weights, never change during a run"), ("zᵢ", "the score (logit) the network gives token i"),
                        ("T", "temperature: divides every logit before the softmax"), ("S, H_k", "instructions and history: the whole input, every call")],
            "arithmetic": [("temperature", f"two tokens whose logits differ by 1 are picked at odds e^(1/T) = {ratio}"),
                           ("calls", f"1 to {N} tool steps, plus 1 final answer if the tool steps run out"),
                           ("instructions", f"≈ {_n(S)} tokens, re-read on every call: up to {_n(S * (N + 1))} tokens a run"),
                           ("tools offered", ", ".join(BLOCKS[t["type"]]["label"] for t in tl) or "none")],
            "freedom": ["Lower T makes tool arguments repeatable; higher T explores. At T → 0 the softmax becomes argmax.",
                        "The model has no state of its own between calls. Remove H_k and step k knows nothing about step k − 1."]}


def _prompt(n, c, g):
    p = n.get("config") or {}
    S = _t(p.get("text"))
    return {"title": "A constant term in every call", "equation": "S_k = S   for k = 1 … N",
            "symbols": [("S", "this text, unchanged for the whole run")],
            "arithmetic": [("length", f"{_n(len(p.get('text') or ''))} characters ≈ {_n(S)} tokens"),
                           ("mode", "replaces the model's own instructions" if p.get("mode") != "append" else "added after the model's own instructions")],
            "freedom": ["Because S never changes it is the part worth caching: a cached prefix is billed in full once and at a fraction afterwards.",
                        "Every rule in S competes for attention with everything in H. A rule that matters belongs near the start, stated once."]}


def _planner(n, c, g):
    return {"title": "One extra call before the work", "equation": "plan = π_θ(P_plan, x),   x′ = x ⊕ plan",
            "symbols": [("P_plan", "the planner's instruction"), ("x", "the task")],
            "arithmetic": [("extra model calls", "1"), ("cost afterwards", "the plan's tokens are re-read by every later call")],
            "freedom": ["The plan is advice in the context, not a constraint: nothing makes a later step follow it."]}


def _critic(n, c, g):
    p = n.get("config") or {}
    R = int(p.get("max_revisions") if p.get("max_revisions") is not None else 2)
    src = next((c["by"][e["from"]] for e in g.get("edges") or [] if e.get("to") == n["id"] and e.get("from") in c["by"]), None)
    N = int((src.get("config") or {}).get("max_steps") or 6) + 1 if src and src["type"] == "llm" else 0
    return {"title": "Accept, or send it back", "equation": "accept(y) ⇔ π_θ(P_critic, x, y) begins with PASS;   else y ← writer(x, y, notes)",
            "symbols": [("y", "the draft"), ("R", f"the revision limit, {R}"), ("N", f"the writer's calls per draft, {N or '—'}")],
            "arithmetic": [("critic calls", f"≤ R + 1 = {R + 1}"),
                           ("worst case", f"(R + 1) + R·N = {R + 1} + {R}·{N} = {R + 1 + R * N} model calls" if N else "the critic rewrites the draft itself: R + 1 calls")],
            "freedom": ["A critic made of the same model shares its blind spots: it catches omissions better than confident errors.",
                        "PASS is a string test on the first word, so the verdict is only as reliable as the critic's obedience to its format."]}


def _summ(n, c, g):
    p = n.get("config") or {}
    L, K = int(p.get("limit") or 6000), int(p.get("keep") or 4)
    return {"title": "A ceiling on the history", "equation": "if |H| > L:  H ← m₁ ⊕ σ(H₂ … H_{c−1}) ⊕ H_c …",
            "shape": f"L = {_n(L)} tokens, keep the last {K} messages, strategy {p.get('strategy') or 'summarise'}",
            "symbols": [("L", "the limit on the history, in tokens (≈ characters ÷ 4)"), ("σ", "a model-written summary, or a note that steps were trimmed"),
                        ("c", "the cut: never between a tool request and its result")],
            "arithmetic": [("without it", "N calls re-read N·x₁ + ρ·N(N − 1)/2 tokens: quadratic in N"),
                           ("with it", f"each call reads at most about B + {_n(L)} tokens: linear in N")],
            "freedom": ["The bound can fail: if the newest messages alone are over L (one huge tool result), nothing can be folded away."]}


def _long(n, c, g):
    p = n.get("config") or {}
    return {"title": "A store outside the weights", "equation": "read: top_k |W(q) ∩ W(d)| over d ∈ M;   write: M ← M ∪ {(x, y)}",
            "symbols": [("M", "saved notes for this agent" + (", one set per person" if p.get("scope") == "per person" else ", shared")),
                        ("W(·)", "the set of words of four letters or more")],
            "arithmetic": [("recalled", f"up to k = {p.get('recall') or 3} notes per run"), ("written", "once, after the model answers")],
            "freedom": ["Word overlap misses paraphrase. Replacing the score with cos(E(q), E(d)) for an embedding E is the usual next step."]}


def _kb(n, c, g):
    return {"title": "Ranked passages (BM25)", "equation": "score(q, d) = Σ_t IDF(t) · f(t,d)(k₁+1) / (f(t,d) + k₁(1 − b + b·|d|/avgdl))",
            "symbols": [("f(t,d)", "how often term t appears in passage d"), ("IDF(t)", "how rare t is across the knowledge base"),
                        ("k₁, b", "saturation and length normalisation")],
            "arithmetic": [("knowledge bases", str(len((n.get("config") or {}).get("kb_ids") or []))),
                           ("per search", "the best passages come back with their [source]")],
            "freedom": ["Lexical ranking finds the words, not the meaning. Every passage returned is re-read on every later call."]}


def _tool(n, c, g):
    p = n.get("config") or {}
    eq = {"web_search": "o = search(a.query)", "web_fetch": "o = text(GET a.url)[:N]", "python": "o = (stdout ⊕ stderr)(sandbox(exec(a.code)))",
          "http": "o = request(a.method, a.url, a.body) if host(a.url) ∈ D", "sub_agent": "o = run(agent_a, a.task)",
          "mcp": "o = tools/call(server, a)", "browser": "o = page(desktop, a)", "sandbox": "o = exec(vm_run, a)", "files": "o = SELECT … FROM sheet", "agent": "o = run(design, a.task)", "context": "S ← S ⊕ facts"}.get(n["type"], "o = f(a)")
    rows = [("calls per run", f"at most {p['max_calls']}" if p.get("max_calls") else "no limit")]
    if n["type"] == "http":
        rows.append(("allowed hosts", ", ".join(p.get("allowed_domains") or []) or "none yet"))
        rows.append(("effects", "changes things" if p.get("allow_writes") else "only reads"))
    return {"title": "A function the model can only request", "equation": eq + ",   a ~ π_θ(· | S, H_k)",
            "symbols": [("a", "the JSON arguments the model wrote"), ("o", "what comes back, as text")], "arithmetic": rows,
            "freedom": ["The model predicts a; the engine decides whether f(a) runs. Every safety property an agent has lives in that gap.",
                        "The model chooses tools from their descriptions alone, so the description is part of the tool's behaviour."]}


def _router(n, c, g):
    routes = (n.get("config") or {}).get("routes") or []
    return {"title": "A branch on one word", "equation": "route = first r ∈ R that π_θ(P_route, x) starts with, else the last",
            "symbols": [("R", ", ".join(routes) or "no routes")],
            "arithmetic": [("model calls", "1"), ("branches run", "exactly 1 of " + str(len(routes)))],
            "freedom": ["Overlapping labels make the choice arbitrary. A catch-all route keeps odd inputs out of the wrong branch."]}


def _parallel(n, c, g):
    k = sum(1 for e in g.get("edges") or [] if e.get("from") == n["id"])
    return {"title": "Branches at the same time", "equation": "time ≈ max_b t_b,   cost = Σ_b c_b",
            "arithmetic": [("branches", str(k)), ("cost", f"about {k}× one branch"), ("time", "about the slowest branch")],
            "freedom": ["Parallelism buys time, not money: every branch pays for its own tokens."]}


def _merge(n, c, g):
    ins = sum(1 for e in g.get("edges") or [] if e.get("to") == n["id"])
    return {"title": "Branches meet", "equation": "y = π_θ(P_join, y₁ ⊕ … ⊕ y_m)  or  y₁ ⊕ … ⊕ y_m",
            "arithmetic": [("inputs", str(ins)), ("model calls", "1" if (n.get("config") or {}).get("instruction") else "0")]}


def _loop(n, c, g):
    N = int((n.get("config") or {}).get("max_calls") or 24)
    return {"title": "A bound on the whole run", "equation": "Σ_blocks calls ≤ N", "shape": f"N = {N}",
            "arithmetic": [("this design could make", f"{c['most']} calls"), ("so a run makes at most", f"{min(N, c['most'] or N)}")],
            "freedom": ["N is the only hard bound on cost across every block and branch; without it each model is held only by its own steps."]}


def _guard(n, c, g):
    return {"title": "Substitutions and a blocklist", "equation": "pass(x) = ¬∃ i : injectionᵢ matches x,   x′ = redact(x)",
            "arithmetic": [("redacts", "emails, phones, card and social security numbers"), ("checked", "only the text passing this block")],
            "freedom": ["Exact about what it matches and blind to everything else. Text that arrives through a tool result never passes this block."]}


def _approval(n, c, g):
    return {"title": "A gate between prediction and action", "equation": "continue ⇔ approve(person, x)",
            "arithmetic": [("on decline", "the run stops with the person's note"), ("on approve", "the run resumes from this checkpoint")],
            "freedom": ["The only place a human check can stop a side effect rather than report it."]}


def _io(n, c, g):
    if n["type"] == "input":
        return {"title": "The first message", "equation": "H₁ = [x]", "arithmetic": [("tokens", "|x| ≈ characters ÷ 4")]}
    s = (n.get("config") or {}).get("schema")
    return {"title": "The answer leaves", "equation": "y valid ⇔ parse(y) ∧ required(y) ⊆ keys(y)" if s else "y = the text that reached it",
            "arithmetic": [("schema", "yes, with up to %s fix-up calls" % ((n.get("config") or {}).get("retries") or 0) if s else "none")]}


MATH = {"llm": _llm, "prompt": _prompt, "planner": _planner, "critic": _critic, "summarizer": _summ, "long_mem": _long,
        "knowledge": _kb, "router": _router, "parallel": _parallel, "merge": _merge, "loop": _loop, "guard": _guard,
        "approval": _approval, "input": _io, "output": _io}


def explain(graph: dict, node_id: str | None = None) -> dict:
    c = _ctx(graph)
    if not node_id:
        return {"label": "This agent", "title": "An agent is a recurrence",
                "equation": "r_k ~ π_θ(· | S, H_k),   H_{k+1} = H_k ⊕ r_k ⊕ f(a_k)",
                "shape": f"at most {c['most']} model calls" + (f", capped at {c['budget']} by the Step budget" if c["budget"] else ""),
                "symbols": [("π_θ", "the model; θ is frozen for the whole run"), ("S", "the instructions"), ("H_k", "the history so far"),
                            ("r_k", "what the model returns on step k: text, or tool requests"), ("f", "the tools; the engine runs them, the model never does"),
                            ("⊕", "append to the end of the message list")],
                "arithmetic": [("stops when", "the model answers in text, its tool steps run out, or the budget does"),
                               ("blocks", str(len(graph.get("nodes") or [])))],
                "freedom": ["Nothing learns during a run. Everything the agent picks up lives in H, which is why its length is the cost that matters.",
                            "Every block changes one term of this recurrence: S, what goes into H₁, which f exist, which a_k may run, or where it ends."]}
    n = c["by"].get(node_id)
    if n is None:
        return {"missing": "That block is not on the canvas."}
    e = (MATH.get(n["type"]) or _tool)(n, c, graph)
    for k in ("symbols", "arithmetic", "freedom"):
        e.setdefault(k, [])
    e.setdefault("shape", "")
    e["label"] = n.get("label") or BLOCKS[n["type"]]["label"]
    return e
