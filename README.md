# Kestrel · AI usage governance

Kestrel meters, governs and coaches how companies use AI.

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

Open http://127.0.0.1:8740. On first run `data/initial_credentials.txt` holds the sign-ins. Change those passwords from the Account page.

Configuration is in `.env`, created from `.env.example`.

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
- Session cookies are HttpOnly and SameSite=Lax, and every write needs a CSRF token.
- Five failed sign-ins lock an account for 15 minutes.
- Strict CSP and security headers on every page. A request id is attached to every response.
- The audit log covers sign-ins, reveals of names, budgets, goals, policy, keys, imports and approvals.
- Behind Cloudflare Tunnel, set `KESTREL_COOKIE_SECURE=true` and `KESTREL_ENV=production`. Production also turns off the `/api/docs` page.

## Operations

- Health: `/healthz` (process) and `/readyz` (database).
- Migrations: Alembic, applied automatically on start (`migrations/`).
- Database: SQLite in WAL mode by default. Set `DATABASE_URL` to use Postgres.
- Tests: `.venv/bin/python -m pytest -q`
- Remove the demo fleet: `.venv/bin/python -m app.seed --wipe-demo`
- Rate limits are per process. Run one worker, or move the limiter to Redis before scaling out.

## Next (v2)

- Vendor API connectors (OpenAI and Anthropic admin usage APIs, Copilot, Gemini) instead of CSV.
- Network-level discovery of unsanctioned AI tools.
- FinOps agent: automatic routing to cheaper models.
- Compliance agent: PII and data-leak checks.
- SSO (SAML/OIDC).
- Redis-backed rate limits.
