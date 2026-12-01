"""The Academy: Kestrel as a tutor. Role-based tracks, short lessons, server-checked quizzes, and hands-on checks
verified from what the person actually did in Kestrel. Passing every lesson of a level earns a certificate, and
the Coach recognises it in the team's channel."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from .activity import log_event
from .auth import Principal, current
from .db import get_db
from .models import (ApiKey, Budget, Build, Certificate, Channel, Conversation, Department, KBDoc, KnowledgeBase, LessonProgress,
                     Outcome, Person, Policy, RoiGoal, Run, Task, UsageEvent, utcnow)

api = APIRouter(prefix="/api/academy")
PASS = 0.67


@dataclass
class Lesson:
    id: str
    track: str
    level: int
    title: str
    minutes: int
    body: str
    quiz: list  # [(question, [options], correct_index, why)]
    check: str = ""  # hands-on check key
    check_text: str = ""


@dataclass
class Track:
    key: str
    title: str
    audience: str
    roles: tuple
    summary: str
    lessons: list = field(default_factory=list)


# ------------------------------------------------------------------ hands-on checks (verified from Kestrel data)
def _uses(db, p):
    return (db.scalar(select(func.count(UsageEvent.id)).where(UsageEvent.person_id == p.id)) or 0) > 0


def _chat(db, p):
    return db.scalar(select(Conversation.id).where(Conversation.person_id == p.id)) is not None


def _build(db, p):
    return db.scalar(select(Build.id).where(Build.owner_id == p.id, Build.kind != "app")) is not None


def _run(db, p):
    return db.scalar(select(Run.id).where(Run.person_id == p.id, Run.status == "ok")) is not None


def _kb(db, p):
    return db.scalar(select(KBDoc.id).where(KBDoc.added_by == p.id)) is not None or \
        db.scalar(select(KnowledgeBase.id).where(KnowledgeBase.owner_id == p.id)) is not None


def _app(db, p):
    return db.scalar(select(Build.id).where(Build.owner_id == p.id, Build.kind == "app")) is not None


def _goal(db, p):
    return p.department_id is not None and db.scalar(select(RoiGoal.id).where(RoiGoal.department_id == p.department_id, RoiGoal.active.is_(True))) is not None


def _budget(db, p):
    return p.department_id is not None and db.scalar(select(Budget.id).where(Budget.department_id == p.department_id)) is not None


def _outcome(db, p):
    return p.department_id is not None and db.scalar(select(Outcome.id).where(Outcome.department_id == p.department_id)) is not None


def _idea(db, p):
    return db.scalar(select(Task.id).where(Task.created_by == p.id)) is not None


def _policy(db, p):
    pol = db.scalar(select(Policy).where(Policy.company_id == p.company_id))
    return pol is not None and (pol.pii_mode or "off") != "off"


def _key(db, p):
    return db.scalar(select(ApiKey.id).where(ApiKey.person_id == p.id, ApiKey.revoked_at.is_(None))) is not None


def _2fa(db, p):
    return bool(p.totp_enabled)


CHECKS: dict[str, Callable] = {"uses": _uses, "chat": _chat, "build": _build, "run": _run, "kb": _kb, "app": _app,
                               "goal": _goal, "budget": _budget, "outcome": _outcome, "idea": _idea, "policy": _policy,
                               "key": _key, "2fa": _2fa}

# ------------------------------------------------------------------ curriculum
T = {t.key: t for t in [
    Track("foundations", "AI foundations", "Everyone", ("member", "dept_head", "analyst", "company_admin", "owner"),
          "What AI is good and bad at, how to ask well, and how to use it safely at work."),
    Track("builders", "Building with AI", "People who automate their work", ("member", "dept_head", "analyst", "company_admin", "owner"),
          "From a good prompt to an agent your team relies on: tools, knowledge, testing, apps."),
    Track("managers", "Leading AI adoption", "Department heads", ("dept_head", "company_admin", "owner"),
          "Pick the right first uses, set ROI goals and budgets, measure value, and bring the whole team along."),
    Track("admins", "Running AI safely", "Admins", ("company_admin", "owner"),
          "Policies, data protection, keys and access, cost routing, and finding AI tools used outside the approved way."),
]}

L = [
    # ---------------- foundations
    Lesson("f1", "foundations", 1, "What AI is (and isn't) good at", 6, """
A large language model predicts plausible next words. That makes it **great at language work**: drafting, rewriting,
summarising, translating, classifying, extracting fields, explaining, brainstorming, and turning messy notes into structure.

It is **weak at** facts it was never given, exact arithmetic over many numbers, anything after its training date, and
knowing what it doesn't know. It can be fluent and wrong at the same time (a "hallucination").

**A useful rule:** use AI where a fast, good-enough first draft saves time *and* a person can check the result in less
time than doing it from scratch. Customer reply drafts, meeting summaries and first-pass data clean-up fit. Final legal
advice, payroll totals and medical decisions don't — not without a human check.

**In Kestrel** every model call goes through the gateway, so it is metered to your team, kept within your company's
policy, and screened for personal data.
""", [("Which task is the best first use of AI?", ["Signing off a contract", "Drafting replies to common customer emails for a person to review",
                                                    "Calculating this month's payroll", "Choosing who gets promoted"], 1,
         "A draft that a person reviews saves time and keeps a human responsible for the result."),
        ("A model gives a confident answer with a specific statistic. What should you do?", ["Use it, models are trained on everything",
                                                                                             "Check the number against a source before relying on it",
                                                                                             "Ask the model if it is sure", "Round it"], 1,
         "Fluency is not accuracy. Check facts and numbers against a source."),
        ("Why does every call go through Kestrel's gateway?", ["To make answers faster", "So use is metered, kept within policy and screened for personal data",
                                                              "To store your prompts for training", "It doesn't matter"], 1,
         "The gateway is how the company governs AI: metering, policy, budgets and data protection.")],
           "uses", "Ask the AI engine one real question from your work (Studio → AI engine)."),
    Lesson("f2", "foundations", 1, "Asking well: the five-part prompt", 8, """
Most bad answers come from vague asks. A good prompt has five parts:

1. **Role & audience** — "You're helping a support agent reply to a frustrated customer."
2. **Task** — "Draft a reply to the email below."
3. **Context** — paste the email, the policy, the facts the model must use.
4. **Constraints** — "Under 120 words. Don't promise a refund. Friendly, not chirpy."
5. **Format** — "Return the reply, then one line on what to check before sending."

Then **iterate**: say what was wrong ("too formal, and it missed the delivery date") instead of starting over.

Give examples when tone matters: one good reply you wrote beats three adjectives. Ask it to say when it is unsure:
"If the email doesn't say the order number, write [ORDER?] instead of guessing."
""", [("Which part most often fixes a generic answer?", ["Saying please", "Adding the context the model must use", "Writing in capitals", "Asking twice"], 1,
         "The model only knows what you give it. Context turns generic into specific."),
        ("The draft is too long and too formal. Best next step?", ["Start a new chat", "Tell it exactly that and ask for a revision", "Switch models", "Give up"], 1,
         "Iterating with specific feedback is faster than starting over."),
        ("How do you stop it guessing missing facts?", ["You can't", "Tell it to mark unknowns (e.g. [ORDER?]) instead of guessing", "Use a bigger model", "Lower the temperature to zero"], 1,
         "Ask it to flag gaps. That turns a silent guess into a visible question.")],
           "chat", "Have one conversation in the AI engine using all five parts."),
    Lesson("f3", "foundations", 1, "Using AI safely at work", 7, """
**Never paste** into any AI tool: customers' personal data you don't need, passwords and keys, card numbers, health
information, or anything marked confidential — unless your company's policy says that tool is approved for it.

Kestrel screens prompts. Depending on your company's policy it will **log**, **redact** (replace with placeholders) or
**block** a prompt that contains things like email addresses, phone numbers, card numbers or keys.

**Use the approved way.** Personal AI accounts (a free chatbot on your phone or browser) send company data somewhere
nobody governs. If the approved setup can't do what you need, say so in **#ai-ideas** — that's how it gets better.

**You stay responsible** for what you send, publish or decide with AI's help. Check it, then own it.
""", [("You need help with a customer complaint that includes their phone number. What do you do?",
           ["Paste it into a personal chatbot", "Use the approved tool; leave out details the task doesn't need", "Email it to a friend", "Post it in a public channel"], 1,
           "Use the governed tool and share only what the task needs."),
          ("Kestrel's policy is set to 'redact'. What happens to an email address in your prompt?", ["It is sent as-is", "It is replaced with a placeholder before the model sees it",
                                                                                                     "The prompt is deleted", "Your manager is emailed"], 1,
           "Redact replaces sensitive values with placeholders so the model never sees them."),
          ("The approved tool can't do something you need. Best move?", ["Use a personal account quietly", "Post the need in #ai-ideas so it can be solved properly",
                                                                          "Stop using AI", "Install a browser extension"], 1,
           "Ideas in the open get solved for everyone, and stay governed.")]),
    Lesson("f4", "foundations", 2, "Checking AI's work", 6, """
Treat AI output like a capable new colleague's first draft: usually helpful, sometimes wrong in ways that look right.

**Quick checks that catch most problems**
- **Facts & numbers:** does each one appear in what you gave it, or a source you trust?
- **Instructions:** did it follow every constraint (length, tone, what not to promise)?
- **Missing pieces:** what did you expect that isn't there?
- **Second opinion:** ask it to critique its own answer against your checklist — then read the critique critically.

**When to stop using AI for a task:** if checking takes longer than doing it, or a mistake would be costly and hard to
spot. Tell your team in your department channel; that's useful knowledge too.
""", [("Best way to check numbers in a summary?", ["Trust them if they look reasonable", "Match each against the source document", "Ask a different model", "Round them"], 1,
         "Numbers must trace back to a source."),
        ("When should you stop using AI for a task?", ["Never", "When checking takes longer than doing it, or errors are costly and hard to spot", "When it's slow", "After 10 uses"], 1,
         "AI should save net time without adding hidden risk.")],
           "idea", "Add one AI idea or task for your team on the Sync board."),
    # ---------------- builders
    Lesson("b1", "builders", 1, "From prompt to agent", 8, """
An **agent** is a saved, reusable way of doing a job: instructions + a model + tools + knowledge, which anyone on your
team can run the same way every time.

Make an agent when you've written the same kind of prompt **three times**. In Studio → Builder:
- **Instructions** — your five-part prompt, written once and tested.
- **Model** — the cheapest model that does the job well. Kestrel's FinOps may route simple tasks to cheaper models.
- **Tools** — web search, your knowledge bases, HTTP calls to your systems, Python for calculations.

**Before you build, search.** Kestrel's Echo warns you when someone already built something similar. Reuse or fork it,
or say how yours differs — duplicates waste money and split everyone's improvements.
""", [("When is it worth turning a prompt into an agent?", ["The first time you use it", "When you've written the same kind of prompt a few times", "Never", "Only for engineers"], 1,
         "Repeated work is where an agent pays off."),
        ("Echo says a similar agent exists. Best response?", ["Ignore it", "Reuse or fork it, or state how yours differs", "Rename yours", "Delete theirs"], 1,
         "Reuse saves money; a stated deviation makes a variant deliberate."),
        ("Which model should an agent use?", ["Always the most expensive", "The cheapest that does the job well", "A random one", "Whatever is newest"], 1,
         "Match the model to the task; it's the biggest cost lever.")],
           "build", "Create your first agent in Studio → Builder."),
    Lesson("b2", "builders", 1, "Give it knowledge (RAG)", 7, """
Models don't know your policies, products or prices. **Knowledge bases** fix that: upload documents, and the agent
searches them and answers from what it finds (retrieval-augmented generation).

**Good knowledge bases**
- One topic per base (e.g. "Returns policy", "IT how-tos"), so search finds the right passages.
- Current documents only; remove old versions or the agent will quote them.
- Tell the agent: "Answer only from the knowledge base. If it isn't there, say so."

**Test it** with five real questions, including one the documents *don't* answer. The right answer to that one is
"I don't know".
""", [("Why use a knowledge base?", ["To make the model faster", "So the agent answers from your documents rather than guessing", "To save tokens", "To train the model"], 1,
         "Retrieval grounds answers in your own documents."),
        ("Which test question matters most?", ["One the documents answer", "One the documents don't answer — it should say it doesn't know", "A joke", "None"], 1,
         "Knowing when it doesn't know is what makes an agent trustworthy.")],
           "kb", "Create a knowledge base and add a document (Studio → Knowledge)."),
    Lesson("b3", "builders", 2, "Test before you share", 7, """
An agent your team relies on needs a quick evaluation:

1. **Write 10 test inputs** from real work: 6 normal, 2 edge cases, 2 that should be refused or escalated.
2. **Run them** (Builder → Test) and read every answer against what a good colleague would say.
3. **Fix the instructions**, not the test. Add the rule the agent missed.
4. **Re-run** all 10 — a fix for one case can break another.

Watch **Runs** after launch: failures, slow runs, and cost per run. The Assay and Improver crew members review agents and
suggest edits; you decide whether to adopt them.
""", [("Why re-run all tests after a fix?", ["It's free", "A fix for one case can break another", "To use tokens", "You shouldn't"], 1,
         "Regressions are common; re-running catches them."),
        ("A test fails. What do you change first?", ["The test", "The agent's instructions", "The model price", "Nothing"], 1,
         "The test describes what good looks like; change the agent.")],
           "run", "Run one of your agents successfully."),
    Lesson("b4", "builders", 2, "Apps and channels", 6, """
Wrap an agent in an **app** when other people need a simple form or page instead of a chat. In Builder, create an app,
describe it, and Kestrel generates it. Apps run in a sandbox and call your agent through Kestrel, so usage is still
metered and governed.

Put your agent where people already talk: in a **channel**, mention it with `@[Agent name]`; in Slack or Teams, a
bridged channel works the same. The crew can hand questions to your agent and your agent's answers land in the thread.
""", [("Why can apps be shared safely?", ["They're private", "They call the agent through Kestrel, so usage stays metered and governed", "They don't use AI", "They're read-only"], 1,
         "The gateway still sits between the app and the model."),
        ("How do you ask your agent something in a channel?", ["Email it", "Mention it with @[Agent name]", "You can't", "Use a webhook"], 1,
         "Mentions route the message to the agent and post its answer in the thread.")],
           "app", "Generate an app in Studio → Builder."),
    # ---------------- managers
    Lesson("m1", "managers", 1, "Choosing your team's first AI uses", 8, """
Struggling teams usually start too big ("automate the department") or too small (one person's experiment). Aim for
**three uses** that are:

- **Frequent** — happens daily or weekly, by several people.
- **Checkable** — a person can review the output quickly.
- **Low-risk** — a mistake is cheap and easy to catch.
- **Measurable** — you can count time saved or items handled.

Collect ideas in **#ai-ideas**; the Intake crew sizes value and effort and checks for something already built. Ask the
Tutor to run a 30-minute session for your team on the first use.
""", [("Which is the best first use?", ["Automating all hiring decisions", "Drafting weekly status updates from team notes", "Replacing the finance system", "A chatbot for the CEO only"], 1,
         "Frequent, checkable, low-risk and measurable."),
        ("Where should ideas be collected?", ["In private notes", "In #ai-ideas, so Intake can size them and spot duplicates", "Nowhere", "In email"], 1,
         "One open funnel prevents duplicate work and gets ideas sized.")],
           "idea", "Add an idea for your department on the Sync board."),
    Lesson("m2", "managers", 1, "ROI goals and budgets", 8, """
**An ROI goal** says what AI should achieve for your department, in a number you can track: hours saved per month,
tickets handled, documents processed. Set the hourly value of the work so Kestrel can turn outcomes into dollars.

**A budget** caps monthly AI spend. Use an alert at 80% and a hard cap only where overspend would really hurt — a hard
cap stops work mid-month.

Every month compare **value logged** against **spend**. If value is below spend, the fix is usually adoption (people
not using it) or fit (the wrong uses), not a cheaper model.
""", [("What makes a good ROI goal?", ["'Use more AI'", "A number you can track, like hours saved per month", "Whatever the vendor suggests", "Token count"], 1,
         "Measurable outcomes beat activity metrics."),
        ("Value is below spend. Most likely fix?", ["Ban AI", "Improve adoption or pick better-fitting uses", "Switch to the cheapest model", "Raise the budget"], 1,
         "Low value is usually low use or poor fit.")],
           "goal", "Set an ROI goal for your department (Departments → your team)."),
    Lesson("m3", "managers", 2, "Bringing the whole team along", 7, """
Adoption stalls for four reasons: **don't know how** (teach), **don't know what for** (show examples from their own
work), **don't trust it** (start with checkable tasks, share wins and catches), **not allowed / not sure if allowed**
(make the policy plain).

Practical moves:
- A weekly 15-minute "show one thing" in your department channel.
- Recognise good use — the Coach posts certificates and wins.
- Budget time: an hour a week to try one task with AI.
- Fair access: people behind get a path (Academy foundations), not a ranking.

Kestrel reports adoption by **department**, never ranking individuals publicly.
""", [("People say they're 'not sure if they're allowed'. Best response?", ["Ignore it", "Make the policy plain and point to the approved tools", "Tell them to be careful", "Block AI"], 1,
         "Uncertainty about rules is a top blocker; clarity removes it."),
        ("How should you treat people who are behind?", ["Rank them publicly", "Give them a clear path, like the foundations track", "Remove their access", "Nothing"], 1,
         "Fair paths build adoption; public rankings build resistance.")],
           "outcome", "Log one outcome (value) for your department."),
    # ---------------- admins
    Lesson("a1", "admins", 1, "Policies that enable", 8, """
A good AI policy says **yes, with guard-rails**, so people use the governed way instead of personal accounts.

In Kestrel → Governance → Policies set:
- **Allowed models / max tier** — e.g. economy and standard for everyone, frontier by exception.
- **Personal data mode** — start with *redact*; use *block* only where data is highly sensitive.
- **Auto-route** — let FinOps send simple tasks to cheaper models.
- **Require 2FA** — for everyone who can build or see spend.

Publish the policy in plain language in #ai-rollout, and keep a channel open for exceptions.
""", [("Why should a policy say 'yes, with guard-rails'?", ["It's cheaper", "So people use the governed way instead of personal accounts", "Lawyers prefer it", "It doesn't matter"], 1,
         "Over-restrictive policies push usage into shadow AI."),
        ("Recommended starting mode for personal data?", ["Off", "Redact", "Block everything", "Log only forever"], 1,
         "Redact protects data while keeping work moving.")],
           "policy", "Turn on personal-data protection (log, redact or block) in Policies."),
    Lesson("a2", "admins", 1, "Keys, access and 2FA", 6, """
Every program that calls models should use a **Kestrel key** that belongs to a person (so usage is attributed and
budgeted), not a shared vendor key. Revoke keys nobody has used for 30 days — the Sentinels flag them.

Turn on **two-factor authentication** for yourself and require it for admins. Connect **SSO** if your company has an
identity provider, so leavers lose access automatically.
""", [("Why do keys belong to people?", ["So usage is attributed and budgeted", "It's required by law", "To limit speed", "No reason"], 0,
         "Attribution is what makes metering and budgets work."),
        ("What should happen to a key unused for 30 days?", ["Keep it forever", "Revoke it", "Share it", "Rename it"], 1,
         "Idle keys are risk with no benefit.")],
           "2fa", "Turn on two-factor authentication for your account (Admin → Account)."),
    Lesson("a3", "admins", 2, "Shadow AI and cost routing", 7, """
**Shadow AI** is AI used outside approved tools. Upload DNS or proxy logs (Governance → Shadow AI) and the Lookout shows
which tools are in use and by how many devices. Treat it as **demand**: each unapproved tool is a need the approved setup
doesn't meet. Sanction the useful ones or give a governed alternative.

**Cost routing**: frontier models cost 10–50× more than economy ones. FinOps routes simple tasks (classification,
extraction, short summaries) to cheaper models and shows the savings. Review the route map monthly.
""", [("Lookout finds many devices using an unapproved chatbot. Best first step?", ["Block it immediately with no alternative", "Find what need it meets and give a governed way", "Ignore it", "Fire people"], 1,
         "Shadow AI is unmet demand; meet it the governed way."),
        ("Which tasks route well to cheaper models?", ["Complex legal reasoning", "Classification, extraction and short summaries", "Everything", "Nothing"], 1,
         "Simple, well-defined tasks rarely need frontier models.")],
           "key", "Create a Kestrel API key for one of your programs (Gateway → Keys)."),
]
LESSONS = {x.id: x for x in L}
for x in L:
    T[x.track].lessons.append(x)


def recommended_tracks(role: str) -> list[str]:
    return [t.key for t in T.values() if role in t.roles]


def reflow(text: str) -> str:
    """Lessons are written with hard wraps; join wrapped lines, keep list items and paragraph breaks."""
    out = []
    for para in text.strip().split("\n\n"):
        lines, cur = [], ""
        for ln in para.splitlines():
            if re.match(r"^\s*([-•]|\d+\.)\s", ln) or not cur:
                if cur:
                    lines.append(cur)
                cur = ln.strip()
            else:
                cur += " " + ln.strip()
        if cur:
            lines.append(cur)
        out.append("\n".join(lines))
    return "\n\n".join(out)


# ------------------------------------------------------------------ API
def _progress(db: DB, pid: int) -> dict:
    return {r.lesson: r for r in db.scalars(select(LessonProgress).where(LessonProgress.person_id == pid))}


@api.get("")
def overview(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    prog = _progress(db, pr.id)
    certs = {(c.track, c.level): c.issued_at.isoformat() for c in db.scalars(select(Certificate).where(Certificate.person_id == pr.id))}
    rec = recommended_tracks(pr.role)
    nxt = None
    for tk in rec:
        for x in T[tk].lessons:
            if (prog.get(x.id) is None or prog[x.id].status != "passed") and nxt is None:
                nxt = {"id": x.id, "title": x.title, "track": T[tk].title}
    tracks = []
    for t in T.values():
        levels = sorted({x.level for x in t.lessons})
        tracks.append({"key": t.key, "title": t.title, "audience": t.audience, "summary": t.summary, "recommended": t.key in rec,
                       "lessons": [{"id": x.id, "title": x.title, "level": x.level, "minutes": x.minutes,
                                    "status": prog[x.id].status if x.id in prog else "new",
                                    "score": prog[x.id].score if x.id in prog else None, "hands_on": bool(x.check)} for x in t.lessons],
                       "levels": [{"level": lv, "certified": certs.get((t.key, lv))} for lv in levels],
                       "passed": sum(1 for x in t.lessons if x.id in prog and prog[x.id].status == "passed"), "total": len(t.lessons)})
    return {"tracks": tracks, "next": nxt, "certificates": len(certs)}


@api.get("/lessons/{lid}")
def lesson(lid: str, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    x = LESSONS.get(lid)
    if x is None:
        raise HTTPException(404, "Lesson not found")
    row = db.scalar(select(LessonProgress).where(LessonProgress.person_id == pr.id, LessonProgress.lesson == lid))
    if row is None:
        db.add(LessonProgress(person_id=pr.id, company_id=pr.person.company_id, lesson=lid, status="started"))
        db.commit()
        row = db.scalar(select(LessonProgress).where(LessonProgress.person_id == pr.id, LessonProgress.lesson == lid))
    return {"id": x.id, "title": x.title, "track": T[x.track].title, "track_key": x.track, "level": x.level, "minutes": x.minutes,
            "body": reflow(x.body), "quiz": [{"q": q, "options": o} for q, o, _, _ in x.quiz],
            "hands_on": x.check_text, "hands_on_done": CHECKS[x.check](db, pr.person) if x.check else None,
            "status": row.status, "score": row.score, "feedback": row.feedback}


class SubmitIn(BaseModel):
    answers: list[int]


@api.post("/lessons/{lid}/submit")
async def submit(lid: str, body: SubmitIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    x = LESSONS.get(lid)
    if x is None:
        raise HTTPException(404, "Lesson not found")
    if len(body.answers) != len(x.quiz):
        raise HTTPException(400, f"Answer all {len(x.quiz)} questions")
    results = [{"correct": a == c, "answer": c, "why": why} for a, (_, _, c, why) in zip(body.answers, x.quiz)]
    score = round(sum(r["correct"] for r in results) / len(results), 2)
    hands = CHECKS[x.check](db, pr.person) if x.check else True
    passed = score >= PASS and hands
    row = db.scalar(select(LessonProgress).where(LessonProgress.person_id == pr.id, LessonProgress.lesson == lid))
    if row is None:
        row = LessonProgress(person_id=pr.id, company_id=pr.person.company_id, lesson=lid)
        db.add(row)
    was = row.status
    row.attempts = (row.attempts or 0) + 1
    row.score = max(row.score or 0, score)
    if passed:
        row.status = "passed"
    fb = [] if score >= PASS else [f"Quiz {int(score * 100)}% — {int(PASS * 100)}% passes. Read the explanations and try again."]
    if not hands:
        fb.append("Hands-on step not done yet: " + x.check_text)
    row.feedback = " ".join(fb)
    cert = None
    if passed and was != "passed":
        log_event(pr.person.company_id, "academy.passed", f"{pr.person.name} passed “{x.title}”", actor=pr.person.name,
                  link="#academy", department_id=pr.person.department_id, db=db)
        db.flush()
        level = [y for y in T[x.track].lessons if y.level == x.level]
        prog = _progress(db, pr.id)
        if all(y.id in prog and prog[y.id].status == "passed" for y in level) and not db.scalar(
                select(Certificate).where(Certificate.person_id == pr.id, Certificate.track == x.track, Certificate.level == x.level)):
            db.add(Certificate(person_id=pr.id, company_id=pr.person.company_id, track=x.track, level=x.level))
            cert = {"track": T[x.track].title, "level": x.level}
            log_event(pr.person.company_id, "academy.certificate", f"{pr.person.name} earned {T[x.track].title} level {x.level}",
                      actor="Coach", actor_type="crew", link="#academy", department_id=pr.person.department_id, db=db)
    db.commit()
    if cert and pr.person.company_id:
        await _recognise(pr.person, cert)
    return {"score": score, "passed": passed, "results": results, "hands_on_done": hands, "feedback": row.feedback, "certificate": cert}


async def _recognise(p: Person, cert: dict) -> None:
    """The Coach congratulates in the person's department channel (or #ai-rollout)."""
    from .crew import engine as CE
    from .db import SessionLocal
    with SessionLocal() as db:
        ch = None
        if p.department_id:
            ch = db.scalar(select(Channel).where(Channel.company_id == p.company_id, Channel.department_id == p.department_id,
                                                 Channel.kind == "department", Channel.archived.is_(False)))
        ch = ch or db.scalar(select(Channel).where(Channel.company_id == p.company_id, Channel.name == "ai-rollout"))
        if ch is None:
            return
        first = p.name.split()[0] if p.name else "Someone"
        post = CE.create_post(db, ch, f"🎓 {first} earned **{cert['track']} · level {cert['level']}**. Nice work — "
                                      f"that's one more person here who can help teammates get started.", "crew", crew_key="coach")
        db.commit()
        pid = post.id
    await CE.mirror_out(pid)


@api.get("/team")
def team(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    """Department-level learning progress for leads and admins. Names only where the viewer may see individuals."""
    if pr.role not in ("owner", "company_admin", "dept_head", "analyst"):
        raise HTTPException(403, "Leads and admins only")
    cid = pr.person.company_id
    q = select(Department)
    if cid is not None:
        q = q.where(Department.company_id == cid)
    if pr.dept_filter():
        q = q.where(Department.id == pr.dept_filter())
    out = []
    for d in db.scalars(q.order_by(Department.name)):
        people = list(db.scalars(select(Person).where(Person.department_id == d.id, Person.active.is_(True))))
        ids = [p.id for p in people]
        learners = set(db.scalars(select(LessonProgress.person_id).where(LessonProgress.person_id.in_(ids))))
        passed = db.scalar(select(func.count(LessonProgress.id)).where(LessonProgress.person_id.in_(ids), LessonProgress.status == "passed")) or 0
        certs = db.scalar(select(func.count(Certificate.id)).where(Certificate.person_id.in_(ids))) or 0
        row = {"department": d.name, "department_id": d.id, "people": len(people), "learners": len(learners), "lessons_passed": passed, "certificates": certs,
               "learner_pct": round(100 * len(learners) / len(people)) if people else 0}
        if pr.can_name_individuals(d):
            row["not_started"] = sorted(p.name for p in people if p.id not in learners)[:50]
        out.append(row)
    return {"departments": out}


def tutor_context(person: Person, db: DB) -> str:
    """What the engine's tutor mode knows about the learner: role, recommended tracks, progress."""
    prog = _progress(db, person.id)
    lines = [f"Learner role: {person.role}. Recommended tracks: " + ", ".join(T[k].title for k in recommended_tracks(person.role))]
    for t in T.values():
        done = [x.title for x in t.lessons if x.id in prog and prog[x.id].status == "passed"]
        todo = [x.title for x in t.lessons if not (x.id in prog and prog[x.id].status == "passed")]
        lines.append(f"{t.title}: passed {len(done)}/{len(t.lessons)}; next: {todo[0] if todo else 'complete'}")
    lines.append("Lessons (summaries): " + " | ".join(f"{x.title}: {x.body.strip().splitlines()[0][:160]}" for x in L))
    return "\n".join(lines)
