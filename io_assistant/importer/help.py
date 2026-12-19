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


# Approach A: paste this into Claude (or ChatGPT / Gemini) with memory on, then
# paste its answer into Account → Import. Its output is read by parse_text:
# one first-person fact per line, which the extractor turns into memory.
PROMPT = """I'm moving my personal context into a local assistant. Using your memory of me and everything you can find in our past conversations, write down everything you know about me.

Rules:
- Write one fact per line, in the first person, as a plain sentence (for example "My sister is called Sara.", "I work at Acme as a data engineer.", "My birthday is 9 June.").
- Be thorough. Cover my name, where I live and have lived, my work and education, the people in my life (with their names and how they relate to me), pets, important dates (birthdays, anniversaries) with the actual dates, my ongoing projects and goals, routines, interests, tools I use, and preferences.
- Only include things I actually told you or that are clearly established. No guesses, no "you seem to", and no advice.
- Leave out passwords, account numbers and anything like them.
- Use short headings if you like, but no tables and no commentary before or after.
- Put the whole list in a single code block so I can copy it in one go."""
