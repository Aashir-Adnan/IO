"""Context budgets per call type, in ONE place.

Characters (~4 per token on these models). Each call type gets a total, the
share of it the running summary may use, and how many verbatim recent turns it
may see. The numbers follow what each call does with the context: routing only
needs the last exchange to resolve "it"; extraction needs names; planning and
phrasing need a little more; the agent loop gets the most (it reasons over
files and prior steps) but stays far inside `agent.num_ctx` (16384 tokens).
Everything is trimmed in Python (conversation/summary.py `render`), never by
the model.
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Budget", "BUDGETS", "WINDOW", "budget_for"]


@dataclass(frozen=True)
class Budget:
    total: int       # chars of context for the whole call (summary + turns)
    summary: int     # of which the summary may take at most this many
    turns: int       # most verbatim recent turns shown


WINDOW = 8           # verbatim turns kept in full; older ones fold into the summary

BUDGETS: dict[str, Budget] = {
    "route":   Budget(total=600,  summary=200, turns=3),
    "extract": Budget(total=900,  summary=350, turns=4),
    "plan":    Budget(total=1500, summary=550, turns=6),
    "respond": Budget(total=1800, summary=650, turns=6),
    "agent":   Budget(total=3200, summary=1100, turns=8),
}


def budget_for(call: str) -> Budget:
    return BUDGETS.get(call, BUDGETS["respond"])
