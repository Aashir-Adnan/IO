# Importing what ChatGPT, Claude and Gemini know about you

IO can read the official data exports of ChatGPT, Claude and Gemini and turn
the personal facts in them (people, places, things, dates, facts about you)
into IO memory. Everything happens on this machine: the file is parsed locally,
the facts are extracted by IO's own model backend, and nothing is sent
anywhere. (If `backend.provider` is `anthropic` or `hybrid`, extraction calls
go to that backend exactly like a chat turn would. With the default local
backend, the import makes no network calls at all.)

Open **Account → Import**, pick or drop the export, wait for the scan, review
the preview, untick anything you don't want, and press **Add to memory**. One
**Undo import** button removes everything that import added.

The in-app help text lives in `io_assistant/importer/help.py`. Keep it in step
with this page.

## Getting each export

### ChatGPT

1. chatgpt.com → profile picture → **Settings**.
2. **Data controls → Export data → Confirm export**.
3. OpenAI emails a download link (minutes; it expires after 24 h). Download the `.zip`.
4. Drop the whole `.zip` into IO.

**Shape.** A zip with `conversations.json` (newer, large exports split it into
`conversations-000.json`, `conversations-001.json`, … and may nest it under a
folder), plus `chat.html`, `user.json`, `message_feedback.json` and uploaded
images, which IO ignores. Each file is a JSON array of conversations:

```json
{"title": "...", "create_time": 1714000000.0, "id": "...",
 "current_node": "n3",
 "mapping": {"n1": {"id": "n1", "parent": null, "children": ["n2"],
                    "message": {"author": {"role": "user"}, "create_time": 1714000000.0,
                                "content": {"content_type": "text", "parts": ["..."]}}}}}
```

`mapping` is a tree, because editing a message forks the conversation. IO walks
from `current_node` back to the root, which is the branch you last saw, and keeps
`author.role == "user"` messages with `content_type` `text` or
`multimodal_text`. In `multimodal_text`, only the string parts are used; image
parts are skipped. Custom instructions (`content_type: "user_editable_context"`,
`user_profile`) are a direct statement about you, so IO keeps them too.

### Claude

1. claude.ai → your initials (bottom left) → **Settings**.
2. **Privacy → Export data**.
3. Anthropic emails a download link (it can take hours; it expires after 24 h).
4. Drop the whole `.zip` into IO.

**Shape.** A zip with `conversations.json`, `users.json` and sometimes
`projects.json`. `conversations.json` is a JSON array:

```json
{"uuid": "...", "name": "...", "created_at": "2025-01-02T10:00:00.000000Z",
 "chat_messages": [{"sender": "human", "text": "...", "created_at": "...",
                    "content": [{"type": "text", "text": "..."}],
                    "attachments": [], "files": []}]}
```

IO keeps `sender == "human"` messages. It uses `text`, or the `text` items of
`content` when `text` is empty. Attachments are pasted files, so they are skipped.

### Gemini

1. takeout.google.com → **Deselect all**.
2. Tick **My Activity** → "All activity data included" → untick everything but
   **Gemini Apps** → OK.
3. Optional: **Multiple formats → Activity records: JSON** (HTML also works).
4. **Next step → Create export**, then download the `.zip` from the email.
5. Drop the whole `.zip` into IO.

**Shape.** Inside the zip: `Takeout/My Activity/Gemini Apps/MyActivity.json`
(or `.html`; older exports say `Bard`). The JSON is one flat array with one entry
per prompt:

```json
{"header": "Gemini Apps", "title": "Prompted my sister Sara is visiting",
 "time": "2025-03-01T10:00:00.000Z", "products": ["Gemini Apps"],
 "safeHtmlItem": [{"html": "<p>the reply</p>"}]}
```

`title` starts with a label that depends on the account language: "Prompted " in
English, "Eingegebener Prompt: " in German, and so on. IO strips the known
labels. Entries that are not prompts ("Used …", "Gave feedback …",
"Selected …") are dropped. The HTML version has the same information in
`div.outer-cell` blocks. There is no conversation grouping: every prompt stands
alone.

## What happens to the file

The parsing and reduction steps are all deterministic (`io_assistant/importer/`):

1. **Safe open** (`safezip.py`): the upload is capped at 2 GB, and only
   recognised JSON/HTML members are read. Each member is capped at 256 MB
   uncompressed, counted while reading, so a zip bomb stops early. Members are
   never written to disk, so path traversal cannot happen, and nothing is executed.
2. **Detect** (`parsers.py`): the service is identified from the JSON's shape
   (`mapping`, `chat_messages`, or `header` + `title` + `time`), not the file name.
3. **Reduce** (`prefilter.py`): keep only your own messages. Drop code blocks,
   quoted lines, URL-only messages, long pastes and messages with attachments,
   split the rest into sentences, keep the sentences that match first-person
   personal-fact patterns ("my wife", "I live in", "my birthday is", "I work
   at", "Sara, my sister", …), and drop near-duplicates.
4. **Batch** (`batching.py`): the surviving sentences are packed into a few
   batches of up to about 2,000 characters each.
5. **Extract** (background job, `worker.py`): one existing `extract` call per
   batch, one at a time. The job waits while you are talking to IO, so your chat
   never queues behind it. Progress is saved after every batch, so an import
   resumes after a restart.
6. **Preview** (`staging.py`): results sit in a staging area (`import_batches`)
   and nothing is in memory yet. The existing resolver (read-only) marks each
   person, place and item as new or matching something IO already knows.
   Health and finance facts, and old to-dos, are left unticked by default.
7. **Add to memory**: the normal `persist_store` path writes the ticked
   results. Every row it creates is listed in `import_rows`, and its source
   utterance is tagged `import:<service>`.
8. **Undo import** deletes exactly those rows. It keeps an entity that something
   outside the import now points to.

## Or paste what an assistant already knows (the quick way)

The official exports can take hours to arrive. The faster route is
**Account → Import → "Or paste what an AI already knows about you"**:

1. Copy the prompt shown there (`io_assistant/importer/help.py: PROMPT`) and send
   it to Claude, ChatGPT or Gemini with memory turned on. It asks for one
   first-person fact per line, inside a code block, with no guesses.
2. Paste the whole answer into the box and press **Read this**.

`parse_text` reads only the code block when there is one, strips bullets, and
treats every line as a statement about you, so the personal-pattern filter is
skipped. A `#` heading starts a section. Duplicates and URL-only lines are
dropped; a URL inside a sentence is kept, because there a link is a fact.

What is deterministic, and the one model call that is left:

| Step | How |
|---|---|
| Facts | Each line becomes a `fact` record **word for word** (`verbatim_facts`). The domain comes from its section heading ("Work history" → job, "People" → social). Nothing is reworded, nothing becomes a to-do, no dates are guessed. |
| Finding names | Code (`importer/names.py`): capitalised runs ("Mutual of Omaha"), model numbers ("512 GB SSD"), quoted titles, a word after "named"/"called". Same text → same list. |
| Known names | A name IO already has (exact name or alias) keeps its type and is never sent to the model (`known_labels`), so a re-import types it the same way. |
| Typing names | **The model**, one call per batch (`LocalBackend.label_names`): each name gets person / place / thing / organisation / other. Ollama decodes to a JSON schema that lists exactly those names, so the model can't add, drop or rename one. Temperature 0 and a fixed seed make it nearly repeatable (GPU arithmetic still flips the odd label between runs, which is why known names skip the model). Organisations and "other" aren't stored (no table for them); the facts still say them. |
| Identity | The resolver. Model aliases are ignored; a vector lookalike is never merged during an import; a name this import created matches only exactly. |
| Linking | Each fact links to the people, places and things whose names it contains. |

Why one model call remains: telling a person from a place from a product
("Deadlock" the game, "Canton" the town, "Quo" the company) needs world
knowledge a lookup table won't have.

**Model.** Imports always use a local model, even when chat uses the Anthropic
backend. `[importer] model` picks it ("" = the instruct model); `"qwen3:8b"`
labels better and loads only while an import runs (unloaded 30 s after).
