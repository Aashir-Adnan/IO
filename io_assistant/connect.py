"""The 'Connect <feature>' card: attached to any reply that says a Google-backed
feature is unavailable, so the fix is one click away. Pure data; the frontend
(components/card.js) starts the sign-in or opens the exact Settings place."""
from __future__ import annotations

NAMES = {"gmail": "Gmail", "drive": "Drive files"}
LABEL = {"not_set_up": "Set up", "not_connected": "Connect", "reconnect": "Reconnect"}


def connect_card(feature: str, state: str, why: str | None = None) -> dict:
    """state: not_set_up | not_connected | reconnect. `act` is "settings" when
    there is nothing to click through yet (no Google OAuth client), else "connect"."""
    return {"type": "connect", "feature": feature, "state": state,
            "label": f"{LABEL[state]} {NAMES[feature]}", "why": why or "",
            "act": "settings" if state == "not_set_up" else "connect"}
