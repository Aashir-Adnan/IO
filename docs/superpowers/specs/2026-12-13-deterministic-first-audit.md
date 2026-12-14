# Deterministic-first audit (2026-12-13)

Rule: `.claude/rules/llm-boundaries.md` "Deterministic first" (uncommitted in the
main checkout when this was written). Branch base: `1e42e46`.

## Measured baseline (before any change)

Real service (`io serve`, local light profile, `qwen3:4b-instruct-2507-q4_K_M`
warm on the RTX 3060, embedder `builtin`), separate DB `io_bench`, port 8766.
`POST /utterance`, read-only messages median of 3, state changes once, in order.
Script: `bench.py` (scratchpad; copy below in "Re-running").

| # | message | path today (local light = split mode) | model calls | latency |
|---|---|---|---|---|
| 1 | hi | route → unknown → agent (1 agent_step) | 2 | 0.35 s |
| 2 | thanks! | route → agent | 2 | 0.37 s |
| 3 | how are you? | route → agent | 2 | 0.44 s |
| 4 | Remind me to call the dentist tomorrow | route → extract → acknowledge | 3 | 3.94 s |
| 5 | I had lunch with Ali at Monal today | route → extract → acknowledge | 3 | 2.35 s |
| 6 | Add milk to my shopping list | route → extract → acknowledge | 3 | 2.32 s |
| 7 | Ali's birthday is on December 20 | route → extract → acknowledge | 3 | 1.83 s |
| 8 | what do I need to do today? | route → plan → phrase | 3 | 2.83 s |
| 9 | what's on this week? | route → plan → phrase | 3 | 3.26 s |
| 10 | when did I last see Ali? | route → plan → phrase | 3 | 2.31 s |
| 11 | any birthdays coming up? | route → plan → phrase | 3 | 2.09 s |
| 12 | how many tasks do I have? | route → plan → phrase (count) | 3 | 1.71 s |
| 13 | what did I do with Sara last month? | route → plan → (empty: template) | 2 | 1.97 s |
| 14 | what's in my Downloads folder? | route → file → index miss → agent (≥2 agent_steps) | 4+ | 7.89 s |
| 15 | mark the dentist thing done | `_COMPLETE_*` precheck (no model) | 0 | 0.02 s |

Short outputs (route, a greeting) cost ~0.15–0.2 s each on this GPU; the cost is
in the long-output calls: extract (~1–2 s), plan (~1 s), phrase/acknowledge
(~0.5–1.5 s), and each agent step.

**Correctness defects the baseline exposed (all model-made, all fixable in Python):**
- #7 ack: "I've saved Ali's birthday is on December 20. It's still open." and #5
  "lunch … It's still open." — the acknowledge model reads `status open` / echoes
  the title. A template from `build_fact_list` data can't do this.
- #12 "There are 0 tasks." with two open tasks — the planner's count subquery
  filtered wrong. A keyword intent → fixed `SubQuery` would not.
- #11 "No birthdays coming up." with Ali's birthday stored — plan didn't target
  occasions/birthday kind.

## Inventory of model calls

| call | where | runs | deterministic alternative | saving | risk |
|---|---|---|---|---|---|
| route | `route/router.py` (split) | every turn not caught by a precheck | keyword/regex intent prechecks for greetings/small talk, common query intents, file listing | 0.15–0.3 s/turn | misroute of a borderline phrase; keep patterns anchored + short, fall through on doubt |
| decide | `decide/planner.py` (combined; anthropic/hybrid/quality) | same as route on those profiles | same prechecks, run before decide | 1–3 s on cloud | as above |
| extract | `extract/extractor.py` | every store | none for general notes; narrow templates possible ("add X to my Y list") | 1–2 s for list adds | low for the narrow list-add pattern; general extraction must stay model |
| plan | `query/planner.py` | every query | fixed `QueryPlan`s for: tasks today / this week / overdue, birthdays coming up, "when did I last see X", "how many tasks/items on X" | ~1 s/query | wrong window → wrong rows; mitigated by `ground_plan` and tests on real DB |
| phrase | `query/respond.py` | every query with rows | templates for count ("You have N open tasks."), task/agenda lists (bullets with `due_label`), last-seen ("You last saw Ali on Sat 13 Dec — lunch at Monal.") | 0.5–1.5 s | template tone stiffer than the persona; keep model for free-form questions |
| phrase (empty) | `respond.py` `_EMPTY` | — | already a template | — | — |
| acknowledge | `orchestrator._store` | every non-gated store | template from the persisted rows: "Saved: call the dentist — due tomorrow." / "Added milk to your shopping list." / "Noted: lunch with Ali at Monal, today." | 0.5–1.5 s per store, fixes the "still open" bug | template variety; one template per kind family (task/list item/event/fact) |
| agent_step | `agent/loop.py` | every `unknown` turn and file-index miss | (a) greeting/thanks/how-are-you → templated persona replies; (b) "what's in <folder>" / "list <folder>" / "how big is <file>" → direct `FsTools.list_dir`/`stat` + template | (a) 0.3–0.4 s; (b) ~7 s | (b) folder-name resolution must go through `FsTools.resolve` + `AccessGate`, same as the agent |
| answer_from_files | `files/search.py` | file questions with hits | none (needs reading comprehension) | — | keep |
| summarize_file | `files/index.py` | per indexed file, background | none; already off the turn path | — | keep |
| web answer synth | `web/answer.py` | uncached news/open web questions (web off by default) | trackers already templated (`_phrase_reading`) | — | keep |
| captions | `files/caption.py` → `Extractor` | per media caption | none (free text) | — | keep |

Already deterministic: task completion (`_COMPLETE_*`, `_pick_candidate`),
web-intent precheck, tracker readings, empty-result reply, gate messages,
store-failure messages, agent grant prompts, `_FILE_CLAIM` grounding.

## Proposed order (value ÷ risk)

1. **Store acknowledgement template** — every store, 0.5–1.5 s, and fixes a
   visible wrong reply. Keep `backend.acknowledge` only as… nothing: the facts
   are fully known in Python.
2. **Direct folder listing** — "what's in my Downloads", "list ~/Documents/x":
   ~7 s → <0.1 s. Precheck before route; `FsTools.list_dir` + template; any
   miss falls through to the existing path.
3. **Small-talk templates** — hi/hello/thanks/how are you/good morning, whole
   message only (anchored regex, ≤4 words). Small saving (0.35 s) but a
   consistent voice and no agent run/audit row for "hi".
4. **Common query intents → fixed plan, skip route + plan**: tasks today /
   this week / overdue, birthdays coming up, last saw X, count of open tasks.
   ~1.2 s each, and fixes the count/birthday misses above.
5. **Count and list templates in `Responder`** when the plan came from (4).
6. Later/maybe: list-add extraction template ("add X to my Y list").

Tests for each: FakeBackend `calls` must not contain the skipped call
(`route`, `plan`, `acknowledge`, `agent_step`), real `io_test` DB, plus a
fall-through test where the model is still called.

## Result (implemented 2026-12-13)

Commits `dc1a5d3` (ack + small-talk templates), `bde44c9` (folder listing),
`b3cabfc` (query intents), plus a follow-up (slug list names in acks, docs).

Same 15 messages, same fresh `io_bench`, same warm model, same bench script:

| # | message | before | after | model calls before → after | reply after |
|---|---|---|---|---|---|
| 1 | hi | 0.35 s | 0.01 s | 2 → 0 | Hi. What do you need? |
| 2 | thanks! | 0.37 s | 0.01 s | 2 → 0 | You're welcome. |
| 3 | how are you? | 0.44 s | 0.01 s | 2 → 0 | Good, thanks. What do you need? |
| 4 | Remind me to call the dentist tomorrow | 3.94 s | 3.15 s | 3 → 2 | Got it: call the dentist, due tomorrow. |
| 5 | I had lunch with Ali at Monal today | 2.35 s | 1.99 s | 3 → 2 | Noted: lunch with Ali at Monal, today. |
| 6 | Add milk to my shopping list | 2.32 s | 1.91 s | 3 → 2 | Added milk to your shopping list. |
| 7 | Ali's birthday is on December 20 | 1.83 s | 2.02 s | 3 → 2 | Noted: Ali's birthday, Sun 20 Dec. |
| 8 | what do I need to do today? | 2.83 s | 0.02 s | 3 → 0 | Nothing for today. (nothing due today/overdue) |
| 9 | what's on this week? | 3.26 s | 0.02 s | 3 → 0 | lunch with Ali, today / call the dentist, due tomorrow |
| 10 | when did I last see Ali? | 2.31 s | 0.02 s | 3 → 0 | You last saw Ali today: lunch with Ali. |
| 11 | any birthdays coming up? | 2.09 s | 0.01 s | 3 → 0 | Ali's birthday, Sun 20 Dec (was "No birthdays coming up.") |
| 12 | how many tasks do I have? | 1.71 s | 0.01 s | 3 → 0 | You have 2 open tasks. (was "There are 0 tasks.") |
| 13 | what did I do with Sara last month? | 1.97 s | 1.88 s | 2 → 2 | unchanged (model path) |
| 14 | what's in my Downloads folder? | 7.89 s | 0.04 s | 4+ → 0 | templated listing |
| 15 | mark the dentist thing done | 0.02 s | 0.05 s | 0 → 0 | unchanged |

Store #7 is within run-to-run noise (extract length varies); stores keep route
+ extract. The wrong answers in #7 (ack), #11 and #12 are fixed.

## Left / next

- **Store routing**: stores still pay a route call (~0.2 s) before extract. A
  "remind me to / add X to my Y list / I need to" precheck could skip it.
- **List-add extraction template** ("add X to my Y list") would skip extract
  too (~1.5 s) — needs care to reuse the learned collection slug.
- **Combined decide mode** (anthropic/hybrid/quality): the prechecks run
  before decide too, so they help there as well; not measured here.
- `backend.acknowledge` and `prompts/acknowledge.txt` are now unused on the
  desktop (the phone app still has its own copy); remove once the phone port
  moves to templates too.
- More intents worth adding when usage shows them: "what's overdue",
  "what's on my <list>", "where did I go last weekend".
