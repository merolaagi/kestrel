"""Kick-start playbooks by department kind: what a department new to AI should try first."""
from __future__ import annotations

PLAYBOOKS: dict[str, dict] = {
    "sales": {"use_cases": ["Account research briefs before calls", "First drafts of follow-up emails",
                            "Call-note summaries into the CRM"],
              "tier": "standard", "goal": ("Value per $1 of AI spend", "value_per_dollar", 8.0),
              "outcome": "revenue_influenced", "budget": 400},
    "support": {"use_cases": ["Suggested replies on incoming tickets", "Ticket triage and tagging",
                              "Knowledge-base article drafts from solved tickets"],
                "tier": "economy", "goal": ("Hours saved this month", "hours_saved", 120.0),
                "outcome": "tickets_resolved", "budget": 300},
    "engineering": {"use_cases": ["Code review assistant on pull requests", "Test generation for legacy modules",
                                  "Incident write-up drafts"],
                    "tier": "frontier", "goal": ("Value per $1 of AI spend", "value_per_dollar", 6.0),
                    "outcome": "code_merged", "budget": 1500},
    "marketing": {"use_cases": ["Campaign copy variants", "Content repurposing (blog to social)",
                                "Competitor page monitoring summaries"],
                  "tier": "standard", "goal": ("Hours saved this month", "hours_saved", 60.0),
                  "outcome": "documents_produced", "budget": 350},
    "finance": {"use_cases": ["Invoice and receipt data extraction", "Variance commentary drafts",
                              "Policy and contract Q&A"],
                "tier": "economy", "goal": ("Hours saved this month", "hours_saved", 40.0),
                "outcome": "hours_saved", "budget": 200},
    "hr": {"use_cases": ["Job description drafts", "Policy Q&A for employees", "Interview question banks"],
           "tier": "economy", "goal": ("Hours saved this month", "hours_saved", 30.0),
           "outcome": "hours_saved", "budget": 150},
    "operations": {"use_cases": ["SOP drafting and clean-up", "Shift-report summaries", "Vendor email triage"],
                   "tier": "economy", "goal": ("Hours saved this month", "hours_saved", 50.0),
                   "outcome": "hours_saved", "budget": 200},
    "legal": {"use_cases": ["Contract clause comparison", "First-pass NDA review", "Regulation change summaries"],
              "tier": "frontier", "goal": ("Hours saved this month", "hours_saved", 40.0),
              "outcome": "hours_saved", "budget": 500},
    "other": {"use_cases": ["Meeting-note summaries", "Email drafting", "Document Q&A"],
              "tier": "economy", "goal": ("Hours saved this month", "hours_saved", 20.0),
              "outcome": "hours_saved", "budget": 150},
}


def for_kind(kind: str) -> dict:
    return PLAYBOOKS.get(kind, PLAYBOOKS["other"])
