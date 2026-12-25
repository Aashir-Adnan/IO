# IO golden prompt set

~170 everyday prompts in 18 categories, with **behaviour checks** (not exact text),
to measure how IO behaves as a personal-memory assistant. `prompts.yaml` is the
versioned data (`version: 1`); `checks.py` holds the check logic; `run.py` is the
real-model runner; `tests/test_golden_det.py` is the CI subset.

## Two ways to run

| | what | model | where |
|---|---|---|---|
| CI subset | deterministic layers only: small-talk templates, compound gate, date grounding, recurrence rules, mail/drive/open prechecks | none | `uv run pytest tests/test_golden_det.py` (normal suite) |
| Real run | the whole set through `Orchestrator.handle` with the configured local models | Ollama | opt-in, below |

```bash
# heavy: one at a time, own DB (io_golden), never the user's `io` DB
io-heavy uv run python tests/golden/run.py --create-db          # first time creates + migrates io_golden
io-heavy uv run python tests/golden/run.py --only recall,lists  # categories and/or case ids
ollama stop qwen3:4b-instruct-2507-q4_K_M                        # afterwards
```

The runner refuses any DB whose name lacks "golden", aborts if free RAM drops
below 1.5 GB (`--min-mem-gb`), retries nothing, writes `tests/golden/results/latest.json`
(gitignored) and prints a per-category scorecard (pass rate, p50/p95 latency) plus a
failures report: exact prompt, route, writes, reply, what was expected, what went wrong.

Isolation: one connection, one outer transaction; the orchestrator's sessions are
SAVEPOINTs of it. Each case is seeded (real embeddings) inside its own savepoint and
rolled back, so nothing is mocked and nothing persists. File access is confined to a
temp sandbox (`allowlist_roots`); Gmail/Drive use a never-connected auth stand-in
(no keychain read), web search is off (default config). The clock is fixed
(`now:`, Thu 2026-12-24 10:00) via `captured_at`.

## Schema

Top level: `version`, `now`, `categories` (slug: description), `seeds`, `cases`.

**seeds**: named memory states (`people`, `places`, `items`, `records` with `kind`,
`domain`, `title`, `due`, `occurred`, `status`, `people` links, optional `collection`),
`extends: <seed>` to build on another. Rows get real embeddings.

**case**: `id`, `cat`, `say` (or `turns: [{say, expect}]` for multi-turn; the previous
turn's pending gate / open question is passed to the next, as the service does),
`seed: [names]`, `expect`, optional `det`.

**expect** (all optional; every key is a check):
`route` (accepted intents) · `none` (no row created, changed or removed) ·
`new` / `changed` (`{records|people|places|items|occasions|collections: N | {min,max}}`) ·
`due_on` / `due_none` · `rrule` · `kind_any` · `reply_must` (all regex) ·
`reply_must_any` · `reply_forbid` · `cards_any` / `cards_none` · `asks` (a short
reply with a question) · `claim: false` (must not say it did something it did not;
sentence-level regex, skipped where a write really happened) · `may_refuse`.
A refusal ("I can't help with that") fails every case by default; the `cannot`
category is exempt since honest "I can't" is the point there.

**det** (CI): `smalltalk: bool`, `compound: bool`, `date: {phrase, is}`,
`rrule: {phrase, rule}`, `open_precheck: bool`, `mail: <action>`, `drive: bool`.
Known gaps are `xfail`ed by id in `tests/test_golden_det.py` (`KNOWN_GAPS`): delete
the entry when IO is fixed. Note: YAML reads a bare `on:` as true, hence `is:`.

Add a case: append to `cases`, run `pytest tests/test_golden_det.py` (well-formedness),
then the real run for that id.

## Sources (design input only; every prompt here is written from scratch)

Researched 2026-12-24 via web search (a developer lookup, not an IO runtime call;
nothing about the user or this repo was sent). No dataset text was copied.

| source | used for | licence |
|---|---|---|
| OpenAI / NBER, "How People Use ChatGPT" (Sept 2025), openai.com/index/how-people-are-using-chatgpt | category mix: practical guidance, information seeking, writing; "asking vs doing" | published report; cited, not reproduced |
| WildChat-1M (allenai/WildChat-1M, ICLR 2024) | register of real user phrasing: typos, run-ons, multilingual, pasted fragments | ODC-BY (earlier ImpACT; changed 2024-06-26) |
| LMSYS-Chat-1M (lmsys/lmsys-chat-1m, ICLR 2024) | same, plus odd/sensitive request styles | custom gated agreement (a third party claims CC BY-NC); not downloaded |
| Schema-Guided Dialogue (Google, DSTC8) | assistant task domains: calendar, reminders-like intents, follow-up slot filling | CC BY-SA 4.0 |
| LongMemEval (ICLR 2025) | memory abilities: information extraction, multi-session recall, temporal reasoning, knowledge update, abstention | MIT (per a secondary source; verify) |
| LoCoMo | single/multi-hop, temporal, adversarial recall | CC BY-NC 4.0 (secondary source) |
| Google Assistant help ("What you can ask"), Which? and press lists of Alexa/Siri/Google commands | reminders, timers, recurring reminders, shopping/to-do lists, "what's on my list" | public support/help pages; phrasing not copied |

Mapping: LongMemEval's abstention + knowledge-update -> `recall` "unknown person" and
`corrections`; temporal reasoning -> `dates`; voice-assistant lists -> `reminders`,
`lists`, `smalltalk`, `cannot` (what a smart speaker does that IO does not); WildChat
-> `noisy`, `phrasing`; ChatGPT usage study -> `howto`, `web`, `odd`.
