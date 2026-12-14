"""How to get each service's data export: the in-app help text for the
Import tab (GET /import/help). docs/importing-ai-exports.md says the same at
length; keep the two in step."""
from __future__ import annotations

__all__ = ["HELP"]

HELP: list[dict] = [
    {
        "service": "chatgpt",
        "name": "ChatGPT",
        "steps": [
            "Open chatgpt.com, click your profile picture, then Settings.",
            "Data controls, then Export data, then Confirm export.",
            "OpenAI emails you a download link (usually within minutes; it "
            "expires after 24 hours). Download the .zip.",
            "Drop the whole .zip here. IO reads only conversations.json (or the "
            "conversations-NNN.json parts) and ignores images and other files.",
        ],
        "file": ".zip, or conversations.json",
    },
    {
        "service": "claude",
        "name": "Claude",
        "steps": [
            "Open claude.ai, click your initials (bottom left), then Settings.",
            "Privacy, then Export data.",
            "Anthropic emails you a download link (it can take a few hours and "
            "expires after 24 hours). Download the .zip.",
            "Drop the whole .zip here. IO reads only conversations.json.",
        ],
        "file": ".zip, or conversations.json",
    },
    {
        "service": "gemini",
        "name": "Gemini",
        "steps": [
            "Open takeout.google.com and click Deselect all.",
            "Tick My Activity, click 'All activity data included', untick "
            "everything except Gemini Apps, then OK.",
            "Optional but better: click 'Multiple formats' and set Activity "
            "records to JSON (HTML works too).",
            "Next step, Create export, then download the .zip from the email.",
            "Drop the whole .zip here. IO reads only the Gemini Apps "
            "MyActivity.json (or .html).",
        ],
        "file": ".zip, MyActivity.json or MyActivity.html",
    },
]
