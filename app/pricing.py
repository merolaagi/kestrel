"""Seed model catalog. Prices are USD per million tokens and are STARTING VALUES ONLY:
verify them against each vendor's current price sheet and edit them on the Models page."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from .models import ModelPrice

# model, provider, family, tier, input $/M, output $/M, upstream model id
CATALOG = [
    ("claude-opus-5-5", "anthropic", "Claude", "frontier", 5.00, 25.00, "claude-opus-5-5"),
    ("claude-sonnet-5-5", "anthropic", "Claude", "standard", 3.00, 15.00, "claude-sonnet-5-5"),
    ("claude-haiku-5-5", "anthropic", "Claude", "economy", 1.00, 5.00, "claude-haiku-5-5"),
    ("gpt-5", "openai", "GPT", "frontier", 1.25, 10.00, "gpt-5"),
    ("gpt-5-mini", "openai", "GPT", "economy", 0.25, 2.00, "gpt-5-mini"),
    ("gpt-4.1", "openai", "GPT", "standard", 2.00, 8.00, "gpt-4.1"),
    ("gemini-2.5-pro", "google", "Gemini", "frontier", 1.25, 10.00, "gemini-2.5-pro"),
    ("gemini-2.5-flash", "google", "Gemini", "economy", 0.30, 2.50, "gemini-2.5-flash"),
    ("deepseek-chat", "openrouter", "DeepSeek", "economy", 0.27, 1.10, "deepseek/deepseek-chat"),
    ("llama-3.3-70b", "openrouter", "Llama", "economy", 0.13, 0.40, "meta-llama/llama-3.3-70b-instruct"),
    ("local-llama", "ollama", "Local", "local", 0.0, 0.0, "llama3.1"),
    ("kestrel-sim-large", "simulated", "Simulated", "frontier", 3.00, 15.00, "sim-large"),
    ("kestrel-sim-small", "simulated", "Simulated", "economy", 0.20, 0.80, "sim-small"),
]

TIER_ORDER = {"local": 0, "economy": 1, "standard": 2, "frontier": 3}


def ensure_catalog(db: DB) -> None:
    have = {m for (m,) in db.execute(select(ModelPrice.model))}
    for model, prov, fam, tier, pin, pout, up in CATALOG:
        if model not in have:
            db.add(ModelPrice(model=model, provider=prov, family=fam, tier=tier,
                              input_per_m=pin, output_per_m=pout, upstream_model=up))
    db.commit()


def cost(mp: ModelPrice | None, tin: int, tout: int) -> float:
    if mp is None:
        return 0.0
    return round(tin / 1e6 * mp.input_per_m + tout / 1e6 * mp.output_per_m, 6)
