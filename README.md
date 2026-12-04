# Kestrel · build with AI, governed

Kestrel is a company AI platform. People describe a job in the **AI engine**; **Architect** turns it into an agent, a multi-agent workflow or a web app; **Echo** warns when something similar already exists; the **Builder** canvas lets anyone wire models, tools and checks together; and everything runs governed: metered per person and department, under budgets and model policy, reachable from Slack and Microsoft Teams.

## vix mode: Kestrel inside vix (v2.13)

vix (the simulated data-center company run by agents) can run its own copy of Kestrel as the place where people build
agents. vix starts it with `KESTREL_MODE=vix` and a shared bridge secret; nothing changes for a normal install.

- **One company.** vix sends its departments, its founder (the owner), its simulated staff and its agents. People who
  sign up join vix as members instead of getting a workspace of their own.
- **The bridge.** vix calls Kestrel's API as a named person (`x-vix-bridge` with the secret, `x-vix-as` with the email),
  so its simulated staff and its agents build and run agents like anyone else. The founder opens Kestrel from vix's
  Agent lab with a signed link that works for two minutes (`/auth/vix`).
- **vix's data as tools.** vix's MCP server is the one private address the HTTP and MCP blocks may reach. The shelf
  gains a **vix** group: data analyst, dashboard builder, tool smith and connector scout.
- **Governance covers the agents too.** vix sends its agents' model calls (`/api/vix/usage`, once per call), with
  department budgets and monthly outcomes from vix's KPIs, so budgets, ROI goals, Scout, FinOps and the drill-downs
  see people and agents together.
- **Hybrid or headless.** When vix decides to run on its agents alone, it hands every build people made to the agent
  of that department (`/api/vix/adopt`, with an "adopted from" note), ends people's sessions and closes sign-in
  (`/api/vix/mode`). The founder still enters from vix, and the engine keeps running the adopted agents.
- **Framing.** `KESTREL_FRAME_ANCESTORS` lists the origins that may embed Kestrel (vix's HQ); without it, framing
  stays denied.

## Linux sandbox block (v2.9)

The **Linux sandbox** block (Builder palette, "hands") gives an agent run its own throwaway Linux machine on the computer of the person running it, through Kestrel Desktop.

- **Tools:** `sandbox_run` (shell), `sandbox_python`, `sandbox_write`, `sandbox_read` and `sandbox_files`. The run's files are in `/work`.
- **Lifetime:** one machine per run. It starts on the first sandbox step and is removed when the run ends, or after 15 idle minutes. A run waiting for an approval keeps its machine. The run's folder stays on the computer (the last 20 runs are kept).
- **Runtimes:** on a Mac with Apple's `container` tool (macOS 26) each machine is its own small virtual machine. Docker, OrbStack, Colima and Podman also work.
- **Settings:**
  - Image (default `python:3.12-slim`), time limit per step, CPUs and memory.
  - Shared folders: named folders the person shared in the app's Sandbox tab, mounted read-only at `/mnt/<name>`. The server can't name any other path.
  - Network, either **none** (the default) or **only the allowed sites**:
    - None: Docker-style runtimes cut the network completely. Apple's runtime has no such switch, so Kestrel turns DNS off and refuses web requests through its proxy.
    - Allowed sites: HTTP(S) goes through a filtering proxy in the app, so programs that ignore proxy settings aren't covered. This mode counts as changing things, so publishing needs a Human approval.
- **Sandbox tab:** in Kestrel Desktop (⌘⇧X). It shows runtime status (with a Start button for Apple's runtime), shared folders, machines running now, and a live log of every command, its output and each allowed or refused site.
- **Export:** includes a Docker version (`--network none`).

## Kestrel Desktop and the Test browser block (v2.8)

`desktop/` is a Mac app (Electron) that opens your Kestrel server in its own window, with a **test browser** beside it that agents can drive. See `desktop/README.md` for build and install.

- **Test browser block** (Builder palette, "hands"):
  - The model can open pages, read them (visible text plus numbered links, buttons and fields), click, type, scroll, go back and take screenshots.
  - Allowed sites limit every page it reaches. Private addresses (localhost, 192.168.x, .local) must be named to be tested.
  - "Look, click and type" counts as changing things, so publishing needs a Human approval. "Only look" doesn't.
  - Works in flow and graph mode. The Python and LangGraph exports include a Playwright version.
- **Desktop link:** the person running the agent must have Kestrel Desktop open. The server queues the step, and their desktop does it and posts back text and a screenshot. Screenshots are kept in `data/shots/` and shown in Physiology, Timeline and run traces.
- **Notifications:** a run waiting for approval, or a failed test run, notifies the desktop of the person who started it.
- **Status:** a "Desktop connected" chip in the header, `GET /api/desktop/status`.

## Drill-down: every number opens (v2.7)

Every name, number, chart point and table row opens what is behind it in a side panel.

- **What you can open:** a company, department, person, model, provider, platform, kind of work, project, key, call outcome, a day, or "everything in view". Each panel shows:
  - totals and value logged
  - the trend by day (by hour for a single day)
  - what it splits into: departments, models, projects, kinds of work, platforms, people and call outcomes
  - the latest calls
- **Keep clicking to narrow.** Inside the panel, a split, a day or a call narrows the slice further, for example Wed 25 Nov › Clinical Operations › Shift handover notes. Breadcrumbs step back. Clicking a call shows every detail.
- **Where it works:** rows on Fleet, Spend, Models, My usage, Departments, People, Scout, Findings, Keys, Quickstart, Directory, FinOps, Runs, the Academy team table and department projects, plus every chart's bars and points.
  - Compliance rows filter the Recent list.
  - Shadow AI tools open their top users and a status decision; days on its chart show which tools were used.
  - Audit entries open with their full detail.
- **Privacy is kept:**
  - People stay anonymous unless names were revealed on People.
  - Opening one person asks for a reason, which goes to the audit log.
  - Private projects are not named.
  - Everything respects the viewer's scope.

## Builder: graph mode, LangGraph style (v2.6)

The Builder has a second mode, switched in the toolbar: **Flow** or **Graph · LangGraph**. A graph design is a state machine, the way LangGraph builds agents, with its loops drawn on the board.

- **State.** Every block reads and writes a shared state: `task`, `messages`, `last_text`, `plan`, `answer`, plus fields you add in Anatomy (with nothing selected). A Model can write its answer into a field and read one with `{state.field}` in its instructions.
- **Wires carry the logic:**
  - A Model makes one call per visit.
  - A Router after it either dispatches the model's tool calls to the tool blocks wired from it, or follows its "done" wire when the model answers.
  - Each tool block has a wire back to the Model. These return wires are drawn up into the model.
  - A Critic has a "pass" wire and a "revise" wire. A classify Router has labelled routes.
- **Bounds.** Loops stop at the step budget (25 visits by default, or the Step budget block) and the run's spending limits. Safety checks graph designs too: unapproved writes block publishing, and a Model-free cycle is refused.
- **Approvals and forks.** A Human approval between the Router and a tool pauses the run. A decline goes back to the model as that tool's result. Every step leaves a checkpoint with the state after it, so the Timeline shows the state at each step and can fork from any step.
- **Convert.** Pressing Graph on a flow design redraws it: plugged-in tools become blocks with their loops, and critics get pass and revise wires. Undo brings the flow design back.
- **Ready-made graph designs** on the shelf: ReAct loop, Reflection loop, Act with approval, Plan/act/replan.
- **Export.** The Python tab writes a LangGraph file that matches the board one to one (StateGraph, conditional edges, interrupts for approvals), calling models through your Kestrel gateway.

## Builder: agent lab (v2.4)

The Builder canvas is a port of the Deep Network Designer's Agent lab, running on Kestrel's governed engine.

- **The board.** On the left is a palette of blocks grouped by system: Senses, Brain, Memory, Hands, Nervous system and Immune system. Below it is a shelf of 28 ready-made agents, and then your company's own agents. You can drag any of them onto the dotted board, or click to add.
- **Undo and save.** Undo is ⌘Z, redo is ⇧⌘Z, save is ⌘S. The toolbar shows whether there are unsaved changes.
- **The organs (blocks):**
  - Brain: Model, System prompt, Planner
  - Memory: Knowledge base, Context, Summarizer, Long-term memory
  - Hands: Web search, Read web page, HTTP/API, Code executor, Sub-agents, Agent, MCP server (HTTP)
  - Nervous system: Router, Parallel, Join, Step budget
  - Immune system: Guard, Critic, Human approval
- **The Agent block.** A ready-made or saved agent can be dropped in as one Agent block. Plugged into a Model, it becomes a tool that model can call; placed in the flow, it runs on whatever reaches it. You can also unpack it into its own blocks, either when you drop it or later with the Unpack button.
- **How runs behave:**
  - Branches run at the same time.
  - A Critic sends the draft back to the model that wrote it, up to the revision limit.
  - A Human approval block pauses the run and saves it; approving resumes it from that point.
  - The Step budget caps the number of model calls in a whole run.
  - Every model call is metered and governed, as before.
- **The inspector tabs:**
  - Anatomy: what the block is, what's inside it, how it behaves and how it fails, plus its settings.
  - Code: the design as a Python or LangGraph file. The file calls models through your Kestrel gateway, so usage outside Kestrel stays metered.
  - Safety: checks before anything runs. A model that can change things must have a person approving first, and outside text must not reach a model that can act. It also checks that guardrails can't be routed around and that there is a bound on model calls. Blocking findings stop a publish.
  - Timeline: one checkpoint per block. You can edit what a block produced and fork the run from there, using either the design it ran with or the one now on the canvas. Approvals and declines happen here too.
  - Study: datasets of test cases graded by required phrases and a model judge, A/B comparisons against another version or another prompt, and a release gate that refuses to publish a version that scores worse.
  - Evolve: proposes variants of one model's instructions and settings, scores each on a dataset, and ranks them. A person applies the winner, which saves a new version.
  - Benchmark: five standard suites (grounding, injection resistance, format, safe refusals, everyday helpfulness), scored by version so a change can be seen to help or hurt.
  - Monitor: runs, errors, p50/p99 latency, tokens and cost by day, with alerts and token use per model call. Time spent waiting for a person's approval is not counted as latency.

## Inside a department (v2.3)

Departments → **Inside a department** shows a full profile for each department:
- Adoption, tokens, spend against budget, value against the goal, projects, Academy progress, top models and the main kinds of work.
- A **stock-style usage chart**. Each day has a box and whiskers for how much each active person used (lightest user, middle half, median, heaviest user). Bars underneath show the day's total, with peaks marked and value days flagged.
- **Click anywhere on the chart** to lay that day's story over it:
  - tokens hour by hour, with the hours that had project runs highlighted
  - what the tokens were for, and which models
  - which projects used them, linked when you may open them
  - direct chat and API calls that weren't tied to any project
  - whether anything came of it: value logged that day or just after, successful runs, versions saved, failures
- Every model call now records the project it served, so a peak can be traced to the project behind it.

Privacy:
- Owners choose a project's visibility: private, team, company or public. A project you may not open shows as "a private agent" with no name and no link.
- Company admins, and now the department's head, can open every project in the department.
- People are named only for viewers who may name individuals.

## Together: crew, channels, Academy (v2.2)

Kestrel is built to be the tutor for a company that has bought AI and is struggling to use it well.

- **Crew.** 14 role agents every company gets, in four groups. They read company data at department level and never rank individuals. With no model key they answer from data alone; with a key they use the same facts as tools.
  - Coordination: **Conductor**, the super agent. It routes messages, keeps everyone in sync and posts a daily situation brief.
  - Adoption & value: **Tutor**, **Intake** (idea funnel with duplicate check), **Adoption** (root cause), **Coach** (skills and recognition).
  - Delivery & quality: **Delivery** (rollout sprints), **Assay** (evaluation), **Improver** (agent edits).
  - Operations & audit: **Command** (owns every problem), **Reader** (documents), **Auditor** (ROI and grades).
  - Governance: **FinOps**, **Compliance**, **Lookout**.
- **Channels.**
  - Rooms where people, the crew and the company's own agents talk. Mention `@Coach` or `@[Agent name]`; un-mentioned messages are routed by the Conductor.
  - Crew members hand off to each other, at most three deep per thread.
  - Concrete next steps land on the Sync board as tasks.
  - **Bridged both ways** with one Slack channel and one Teams conversation. In Slack or Teams, mention @Kestrel and type `link <channel>`. Everything said in either place appears in the other and in Kestrel, and the crew answers everywhere.
- **Sync.** The Conductor's brief, a task board (To do, Doing, Blocked, Done), who is online and where, and an activity feed of builds, runs, tasks, lessons and crew hand-offs.
  - Flagging a task blocked brings in the Command crew.
  - Echo also checks new ideas against the board.
  - The Builder shows who else is editing. A save made on an older version is caught, and the person chooses whether to keep theirs or load the newer one.
- **Academy.**
  - Four tracks by role: AI foundations (everyone), Building with AI, Leading AI adoption (department heads) and Running AI safely (admins). 14 lessons in all.
  - Each lesson has a quiz checked on the server and a hands-on step Kestrel verifies from what the person actually did, such as asking the engine, building an agent, setting an ROI goal or turning on redaction.
  - Finishing a level earns a certificate, and the Coach says so in the team's channel.
  - The AI engine has a **Tutor** mode that knows the learner's role and progress.
- **Sample company.** With the demo enabled, **Harbor & Pine** is a struggling company:
  - 70 people with 13% adoption and nobody learning.
  - Frontier-model overspend in Marketing.
  - Customer data pasted into prompts with no policy, and four unapproved AI tools.
  - Two teams who built the same agent.
  - The crew has already started working on it in #ai-command, #ai-rollout, #ai-ideas and #ai-risk. Sign in as `admin@harbor.demo`. To add it to a running install: `.venv/bin/python -m app.seed --add-sample`, or as the owner, **Settings → Load demo fleet**.

## Studio (v2)

- **AI engine.** A chat home with three modes:
  - *Build:* Architect asks what you need and drafts a spec.
  - *Chat:* any model in the catalog.
  - *Talk to an agent:* any agent your company built.
- **Echo (duplicate hints).** Every new idea is compared with the builds you can see, using TF-IDF over names, descriptions and prompts. Above the Settings threshold, Echo shows the matches. You can reuse one, fork one, or state how yours differs. Creating it anyway requires that deviation note, which is stored on the build.
- **Builder canvas.** Drag-and-drop blocks grouped like DNN AgentLab's anatomy:
  - *Senses:* input and output (output can also post to Slack or Teams).
  - *Brain:* a model, any provider, with instructions.
  - *Memory:* a knowledge base, or standing context.
  - *Hands:* web search, read page, HTTP/API with vault credentials, Python sandbox, sub-agents.
  - *Nervous system:* router and merge.
  - *Immune system:* a guard (redacts personal data, blocks injection) and a critic.
- **Starter templates.** Single agent, ReAct, RAG, planner–executor–critic, debate, guarded triage, supervisor.
- **Every build has:**
  - versions and restore
  - forks that remember where they came from
  - comments
  - visibility: private, team, company or public
  - test runs with a full trace (each step, tool call, tokens and cost)
  - schedules, which can post results to Slack or Teams
  - sharing to Slack or Teams
- **Generated apps.** Architect writes a single-file web app, served at `/apps/<slug>` in a sandboxed origin: it cannot read Kestrel's data or your session. It calls its linked agent through `kestrel.ask()` with a short-lived signed token, and usage is metered to the viewer.
- **Knowledge bases.** Upload PDF, Word, text, Markdown, CSV, JSON or HTML. Documents are split into passages and searched with BM25; no embedding provider is needed.
- **Vault.** Per-company API credentials for the HTTP block, encrypted. Agents never see the values, and they are only sent to domains the block allows.
- **Python sandbox.** Ported from AgentLab. The code runs in a throwaway folder with no secrets, CPU, memory and file limits, and an audit-hook guard: no network, no programs, writes only to its folder. It also runs inside macOS `sandbox-exec` or Linux `unshare -rn`.
- **Slack.**
  - Events API (mentions and direct messages) and a `/kestrel` command, both verified with HMAC signatures.
  - Commands: `list`, `use <agent>`, `<agent>: question`.
  - Each Slack user is matched to a Kestrel person by email, and their usage is metered to them.
  - An app manifest generator.
- **Microsoft Teams.**
  - A Bot Framework endpoint that checks the JWT against Microsoft's keys, the audience and the serviceUrl.
  - Personal, team and group chats.
  - A downloadable Teams app package.
- **Alerts.** Slack incoming webhooks and Teams Workflows webhooks carry Scout findings, failed runs, shared builds and scheduled results.

Everything the Studio runs goes through the same governance as the gateway: company model policy, department hard caps and per-person metering.

## Governance swarm (v2.1)

- **FinOps.**
  - With auto-routing on, simple work (summarize, translation, chat, data_extraction) asked of a frontier model goes to the cheapest economy model from the same provider, or to your own mapping.
  - Responses carry `X-Kestrel-Routed-From`, and each routed call records what it saved.
  - The agent flags remaining savings (approving turns routing on), spend spikes (over 3× a department's usual day) and idle keys (approving revokes them).
- **Compliance.**
  - Every prompt is scanned before it leaves: emails, phone numbers, Luhn-checked card numbers, SSNs, IBANs, API keys and private keys.
  - Policy per company: off, log, redact or block. Events record the kinds found and the action taken, never the data.
  - The agent flags departments with repeated events and proposes redaction.
- **Lookout (shadow AI).**
  - Upload or push DNS and proxy logs (Pi-hole/dnsmasq, CSV, JSON lines, proxy lines) with a per-company ingest token. Only lines that match about 60 known AI services are kept.
  - Mark each tool sanctioned or blocked. Lookout flags unsanctioned tools used by three or more people or devices.
- **Vendor connectors.** Daily usage from the OpenAI Admin API (by model, project, user and key; users matched to people by email) and the Anthropic Admin API (by model, workspace and key). Vendor ids can be mapped to departments. Re-syncing replaces rows rather than duplicating them.
- **Single sign-on.**
  - OpenID Connect per company: Okta, Entra ID, Google Workspace, Auth0, Keycloak.
  - PKCE, state and nonce; the ID token is verified against the provider's keys.
  - Optional auto-provisioning. Optional enforcement turns password sign-in off for those domains; the owner keeps a password as a break-glass.
- **Two-factor sign-in.** TOTP that works with any authenticator app, with replay protection and 10 single-use recovery codes. Companies can require it.
- **Redis rate limits.** Set `REDIS_URL` so per-key and per-IP limits hold across several workers. Without it, limits are per process.

## Connect Slack and Teams

1. **Settings → Slack & Teams:** paste the Slack bot token and signing secret, and the Teams bot app ID and client secret. Set the Public URL to `https://kestrel.fueldeskpro.com`.
2. **Slack:** on **Integrations**, open *Slack app manifest*, create the app from it at api.slack.com/apps, and install it. Since 2.2 the manifest also asks for `chat:write.customize`, `channels:history` and `groups:history`, and the `message.channels` and `message.groups` events, so bridged channels work and crew replies show under the crew member's name. An app created from an older manifest needs those scopes added, then a reinstall.
3. **Teams:** create an Azure Bot whose messaging endpoint is the URL shown on **Integrations**, then upload the downloaded Teams app package in Teams.
4. **Integrations → This company:** add your Slack workspace ID and Microsoft 365 tenant ID, plus the alert webhooks.
5. **Bridge a channel:** invite @Kestrel to a Slack channel (or add the bot to a Teams team), mention it and type `link ai-rollout`. You can also paste the channel id in the channel's Settings in Kestrel.


- **Gateway** (OpenAI-compatible, `/v1/chat/completions` and `/v1/models`): personal keys, routing to Anthropic, OpenAI, Gemini, OpenRouter, Ollama or the built-in simulator. Streaming is supported. Every call is metered: model, tokens, cost, latency, bytes and kind of work.
- **Governance**: per-company model policy (allow and block lists, highest tier, required task tags), per-department monthly budgets with soft or hard caps, per-key rate limits.
- **ROI**: each department sets one goal (value per $1, hours saved, or value per million tokens) and logs outcomes. Each outcome is tagged as self-reported, from a KPI system, or an estimate.
- **Hawk-eye view**: AI maturity is scored 0–100 per department and company from six signals (adoption, depth, breadth, value, governance, efficiency). Companies new to AI rise to the top of Fleet.
- **Agents**:
  - **Scout** sweeps on a schedule and files findings: kick-start plans, missing budgets or goals, budget burn, frontier models used for simple work, low adoption. It only proposes; a person approves and it applies.
  - **Bystander** is the helper on every page. It gives nudges unprompted and answers questions from the data the viewer may see. It uses Claude when `ANTHROPIC_API_KEY` is set and falls back to rules otherwise.
- **Privacy**: individuals are anonymous by default. Named views need a role (owner, company admin, or the department's head) and a stated reason, and every reveal is audited.
- **Connectors**: CSV import for vendor usage exports (ChatGPT Enterprise, Copilot, Claude, Gemini and others), so usage outside the gateway still counts.

## Run

```
./serve.sh
```

Open http://127.0.0.1:8740 (or https://kestrel.fueldeskpro.com).

- **First visit:** with no accounts yet, Kestrel shows a setup screen. The first account becomes the platform owner. You can tick "Load a demo fleet" for sample data.
- **After that:** anyone can create an account from the sign-in screen. They get their own company workspace and are its admin. The owner chooses on the Settings page whether sign-up is open, needs email confirmation, or is closed.
- **Settings page (owner only):** provider keys and base URLs (Anthropic, OpenAI or Azure/compatible, Gemini, OpenRouter, Ollama), gateway limits, Scout schedule, Bystander model, sign-up policy, SMTP email and the public URL. Secrets are encrypted at rest and only their last four characters are ever shown. Each provider and email has a Test button.
- **`.env`:** holds only boot settings: port, database, secret key.

Keep it running across reboots: `scripts/install-launchd.sh`.
Publish on the tunnel: `sudo scripts/add-tunnel-route.sh`. This adds `kestrel.fueldeskpro.com → localhost:8740` to `/etc/cloudflared/config.yml` and restarts cloudflared.

## Accounts

- Email sign-up. Optional email confirmation.
- Forgot-password links, valid 1 hour.
- Email invitations when an admin adds someone without a password, valid 72 hours.
- Someone an admin already added can claim their account by signing up with the same email; they must confirm the inbox first.
- Public sign-up, reset and confirm endpoints are rate-limited per IP.
- Session cookies are marked Secure automatically when the request came over HTTPS, as it does through Cloudflare Tunnel.

## Roles

| Role | Sees | Can |
|---|---|---|
| owner | every company (Fleet) | everything, model catalog and prices |
| company_admin | one company | budgets, goals, policy, keys, import, directory, reveal names |
| dept_head | one department | budget, goal and keys for that department, reveal names in it |
| analyst | one company, read-only | no named individuals |
| member | their own usage | keys, log outcomes |

## Security

- Passwords are hashed with scrypt. Sessions and API keys are stored only as keyed HMAC hashes.
- Session cookies are HttpOnly, SameSite=Lax, and Secure on HTTPS. Every write needs a CSRF token.
- Five failed sign-ins lock an account for 15 minutes.
- Strict CSP and security headers on every page. A request id is attached to every response.
- The audit log covers sign-ins, reveals of names, budgets, goals, policy, keys, imports and approvals.
- `KESTREL_ENV=production` turns off the `/api/docs` page.
- Provider keys and the SMTP password are encrypted with a key derived from `KESTREL_SECRET_KEY` (or `data/.secret_key`). Back that key up together with the database.

## Operations

- Health: `/healthz` (process) and `/readyz` (database).
- Migrations: Alembic, applied automatically on start (`migrations/`).
- Database: SQLite in WAL mode by default. Set `DATABASE_URL` to use Postgres.
- Tests: `.venv/bin/python -m pytest -q`
- Load or remove the demo fleet: Settings → Demo fleet (or `.venv/bin/python -m app.seed --wipe-demo`)
- Rate limits are per process. Run one worker, or move the limiter to Redis before scaling out.

## Next

- Streaming replies in the AI engine.
- Microsoft Purview and Google DLP integration.
- SAML for identity providers that do not offer OIDC.
- More vendor connectors (Gemini, Azure OpenAI, Bedrock).
- Python-backed apps (multi-file and server side) on the Builder.

## Changelog

### 2.13.0
- vix mode: Kestrel as the agent workspace inside vix. One company, the bridge, the vix shelf group, vix agents' usage under governance, adopting builds when vix goes headless, and embedding in vix's HQ. Off unless vix starts Kestrel with `KESTREL_MODE=vix`.

### 2.12.3
- Workstation setup script: the summary no longer stops with "FAILED[@]: unbound variable" when nothing failed (macOS bash 3.2).

### 2.12.2
- Kestrel Desktop: on a fresh install, after you enter the server on the first screen, the app now links to the page right away. Before, Test browser and Sandbox showed "lives in Kestrel Desktop" until the app was quit and reopened.

### 2.12.1
- Tidier, lighter left nav like the Claude app: a plain "+ New" (the arrow beside it opens Build, Chat, Agent and Tutor), lighter background and thinner icons.
- Company, department and period now open as a menu in the same style as the rest of the nav, with a tick on the current choice.
- The message box is slimmer and sits at the bottom of the window; the model picker, mic and send sit together on the right.

- **2.12.0: Files**
  - **Files page (Studio):** a library of spreadsheets and documents.
    - **Adding files:** drag and drop or upload (CSV, Excel .xlsx, Word, PDF, PowerPoint, text, JSON, HTML or anything else, up to 50 MB); paste a link (Google Drive, Sheets, Docs, Dropbox, OneDrive and Box share links are turned into downloads, and private network addresses are refused); or import from Google Drive, OneDrive and SharePoint, Dropbox or Box.
    - **Connecting a service:** each one needs an OAuth app set up once under Settings › File sources, then each person connects their own account. Access is read-only and Kestrel imports a copy.
    - **Previews:** each file has a preview; spreadsheets also have a SQL box.
    - **Who can see each file:** Only me, My team or Whole company.
    - **Knowledge:** "To knowledge" adds a file's text to a knowledge base, and the Knowledge page has "Add from Files".
  - **Chats:** the + button in the message box uploads, picks from Files, takes a link or opens a connected source. Dropping or pasting files also attaches them. Attached spreadsheets go to the model as outlines (sheets, columns, first rows) and documents as text.
  - **Agents:** a new **Files** block (Memory) lets an agent list its files, read documents page by page, and query spreadsheets with read-only SQL. Each sheet is a table, queries have a time limit, and at most 200 rows come back. The exports use pandas and SQLite.
  - 100 tests.

- **2.11.1:**
  - Restarts can't hang any more: shutdown is limited to 8 seconds, desktop long-polls are released on shutdown, and `serve.sh` and `install-launchd.sh` force-stop an old Kestrel that won't exit.
  - This fixes "Bad gateway" after an update.

- **2.11.0:**
  - **Sidebar like the Claude app, no top bar.** From top to bottom:
    - New chat, which opens to Build, Chat, Talk to an agent and Tutor
    - Search (⌘K)
    - Studio, then Test browser and Sandbox
    - More: the other sections, each opening to its pages
    - Recents: your chats
    - At the bottom, the company and period pickers, and your profile menu (account, admin, dark mode, help, Kestrel Desktop, sign out)
    - It collapses to icons, and on phones it slides in.
  - **Small message box:** Enter sends, Shift+Enter adds a line, and the model or agent picker sits inside it.
  - **Voice input:** Chrome and Safari dictate in the page. Kestrel Desktop and other browsers record and transcribe on the server through Settings › Voice (OpenAI-compatible, such as an OpenAI key or a local Whisper server).
  - **`/download`:** a page for Kestrel Desktop. The files need a signed-in account. `scripts/publish-desktop.sh` builds and publishes with a SHA-256.

- **2.10.2:** Kestrel Desktop: a draggable line between Kestrel and the side panel. Drag it to resize; double-click it to reset. The width is remembered.

- **2.10.1:**
  - Test browser and Sandbox are listed under Studio in the left panel.
  - In Kestrel Desktop they open its side panel. In a web browser they explain how to get the app.

- **2.10.0:**
  - Cleaner layout. Studio is home in the left rail.
  - The other sections (Together, Overview, Departments, Governance, Gateway, Admin, your account, sign out) moved into the menu under your name at the top right, like GitHub. Each section lists its pages there.
  - Opening a section shows its pages in the rail, with "Back to Studio".
  - Kestrel Desktop uses the standard Mac title bar, so the window buttons no longer sit on the logo.

- **2.9.0:**
  - Linux sandbox block: a throwaway machine per run on the runner's computer (Apple container, Docker, OrbStack, Colima or Podman).
  - Read-only shared folders, network none or an allowlist proxy.
  - Sandbox tab in Kestrel Desktop.
  - Docker export.
  - 96 tests, plus an end-to-end run with Docker.

- **2.8.0:**
  - Kestrel Desktop, a Mac app (Electron) with a test browser.
  - The Test browser block and the desktop link (long-poll jobs, results, screenshots, notifications).
  - Playwright export of browser steps.
  - 95 tests, plus an end-to-end run in Electron.

- **2.7.0:**
  - Drill-down everywhere: a side panel that opens any number, row or chart point and narrows step by step.
  - Fix: Shadow AI (and other governance pages) said "Pick a company" for the owner even with a company picked.
  - Shadow AI days list their tools; compliance events carry their department.
  - 91 tests.

- **2.6.1:**
  - The platform owner can create builds. An owner belongs to no company, so New build asks which company the build is for, and Builder actions use the company picked in the menu at the top.
  - 88 tests.

- **2.6.0:**
  - Graph mode in the Builder: LangGraph-style state machines with loops drawn on the board, conditional wires, editable state, per-step state in the Timeline, and forks from any step.
  - Convert a flow design to graph mode; four ready-made graph designs; one-to-one LangGraph export; safety checks for graphs.
  - 87 tests.

- **2.5.0:**
  - Evolve and Benchmark tabs, as in DNN's Agent lab.
  - Monitor latency no longer counts time waiting for approval.
  - 81 tests.

- **2.4.1:**
  - The Builder now matches DNN's Agent lab side by side: a toolbar with New (starting designs), Open, Clear, help and full screen, plus a filled Run button.
  - Single-line palette, ports on both sides, and dotted plug-in wires into the model's input.
  - DNN's two-row inspector tabs: Anatomy (DNN's own layout), Code (a block's lines), Maths (its equation and this design's numbers), Physiology (run it, replay the signal across the board, tokens per call), and Python (the whole file).
  - Ready-made designs no longer overlap.

- **2.4.0:**
  - Agent lab in the Builder: the canvas look, the anatomy inspector, new blocks, the shelf of 28 ready-made agents with drag-and-drop, Agent blocks you can unpack, undo/redo.
  - Parallel branches, revision loops, durable approvals, checkpoints and forks.
  - Safety, Python/LangGraph export, studies with judges and A/B, release gates, Monitor.
  - Migration 0007; 78 tests.

- **2.3.0:**
  - Department profile, the stock-style usage chart and the click-anywhere day overlay.
  - Usage is attributed to projects (migration 0006).
  - Department heads can open all of their department's projects.
  - The demo companies now have projects with runs.
  - Scout no longer files a low-adoption finding for a department that had a kick-start this month.
  - 70 tests.

- **2.2.2:** `python -m app.seed --add-sample` adds Harbor & Pine from the command line and prints its sign-ins. It works with or without the demo fleet.

- **2.2.1:**
  - Every company now gets #ai-command, #ai-rollout, #ai-ideas, #ai-risk and one channel per department the first time anyone opens Channels or Sync, with a welcome and a brief from the Conductor.
  - Static files are stamped with the release and revalidated, so a browser never mixes old and new scripts. This was the cause of “window.K.md is not a function”.

- **2.2.0:**
  - The crew: 14 role agents led by the Conductor, with data-backed replies, hand-offs, tasks and a daily situation brief.
  - Channels, with two-way Slack and Teams bridging.
  - Sync: board, presence, activity feed, and catching saves that clash.
  - The Academy: four tracks, 14 lessons, quizzes, hands-on checks and certificates, plus the Tutor mode in the AI engine.
  - The Harbor & Pine sample company.
  - Echo stems words and checks the board too. FinOps shows the routing opportunity even before economy-model keys are added.
  - Migration 0005; 62 tests.

- **2.1.1:** `install-launchd.sh` falls back to `launchctl load` when `bootstrap` fails, waits until Kestrel answers, and prints the launchd status and log if it doesn't.
- **2.1.0:**
  - FinOps auto-routing and agent; compliance scanning and agent.
  - Shadow-AI discovery (Lookout) with log upload and push.
  - OpenAI and Anthropic usage connectors.
  - OIDC single sign-on, TOTP two-factor sign-in, Redis rate limits.
  - "Run the governance swarm" button.
  - Migration 0004; 54 tests.
- **2.0.0:**
  - The AI engine with Architect and Echo.
  - The Builder canvas: AgentLab-style blocks, six tools, routers, guards and critics.
  - Workflows, generated sandboxed apps, knowledge bases, the vault and schedules.
  - Two-way Slack and Teams, plus alert webhooks.
  - Governance applies to every run.
  - Fixed `/api/me` returning the email-setup flag in place of the user's email.
- **1.1.1:** the tunnel route script finds the cloudflared service and config it actually uses, detects tunnels managed from the Cloudflare dashboard, restarts the right service, and checks the public URL.
- **1.1.0:**
  - Email sign-up, with a first-run owner setup.
  - Email confirmation, password reset and invitations.
  - In-app Settings for every provider, email, sign-up and gateway option, with secrets encrypted and Test buttons.
  - Demo fleet is now opt-in.
  - Secure cookies set automatically on HTTPS.
  - launchd service and Cloudflare Tunnel route scripts.
- **1.0.0:**
  - Gateway, budgets, ROI goals, maturity scoring, Scout and Bystander, privacy-gated people view, audit log.
