# Model backends

**The `Backend` interface** — one Protocol, all model use behind it:

```
class Backend(Protocol):
    def route(self, utterance: str) -> Intent: ...
    def extract(self, utterance: str, now: datetime) -> ExtractionResult: ...
    def plan(self, question: str, now: datetime) -> QueryPlan: ...
    def phrase(self, question: str, rows: list[dict], shape: AnswerShape) -> str: ...
    def decide(self, utterance, now, *, context, files_enabled) -> Plan: ...  # optional
```

**`decide` — the unified planner** (`io_assistant/decide/`, spec
`2026-09-09-unified-decide-pipeline-design.md`). One call that returns a
`Plan` = ordered `Step`s (`store` w/ inline extraction | `query` | `file` |
`action` slug | `unknown`), so a turn can be multi-intent
("remind me X and what's on Friday" → a store step + a query step, merged into
one reply by `Orchestrator._merge_results`; a gate on any step pauses the turn).
`DecidePlanner` picks the mode from `[backend].decide` (`auto` default →
**combined** on anthropic/hybrid + local `quality`, **split** — the tuned
route+extract — on local `light`). Any parse/backend failure falls back to
split, so a bad response never breaks a turn. `AnthropicBackend.decide` is
implemented; `LocalBackend` has no `decide` (always split).
`io_assistant/actions/registry.py` lists the `action` slugs
(`open_folder`/`show_photos`/`search_files`) + their arg schemas; the
orchestrator validates the slug/args before dispatching to a whitelisted
handler. Grounding/persist/SQL stay deterministic — `decide` is route+extract+
plan folded together, nothing more (LLM boundary intact).

- **LocalBackend** — talks to Ollama. Default. Enforces the resource budget
  (on-demand load, short `keep_alive`, one model at a time, capped threads).
- **AnthropicBackend** — uses the `anthropic` SDK. Default model
  `claude-haiku-4-5` ($1 / $5 per 1M tokens); `claude-sonnet-5` available for
  more extraction quality. The user provides their own credential; IO never
  creates or manages it.
- **HybridBackend** — cheap high-frequency `route` goes local; quality-sensitive
  `extract` / `plan` / `phrase` go to Anthropic.

Selected in `config.toml`:

```toml
[backend]
provider = "local"          # "local" | "anthropic" | "hybrid"
profile  = "light"          # "light" | "quality"  (local/hybrid only)
anthropic_model = "claude-haiku-4-5"
```

**Embeddings are always local** (`embed()` → Ollama `nomic-embed-text`),
regardless of `backend.provider`, so the pgvector space stays stable — switching
provider never requires a re-embed. Changing the embedding model is an Alembic
migration + backfill.

**Why the swap is safe** — the LLM boundary (see `architecture.md`): the model
only routes/extracts/plans/phrases; all SQL, dates, filtering and ranking are
deterministic. A weaker model extracts less well but cannot corrupt the
datastore.

**When to switch** — poor extraction quality on `light` for the user's phrasing
→ try `quality`, then `hybrid`, then `anthropic`. Machine too GPU-loaded by
other work → `anthropic` (only Whisper stays local; STT can be disabled to go
fully thin). Absolute offline requirement → stay `local`, accept the quality
ceiling.

**Prompting small local models (learned 2026-09-07, llama3.2:3b)** — a 3B model
in Ollama `format: json` mode is brittle about prompt shape:
- Do NOT put `ExtractionResult.model_json_schema()` in the prompt — the verbose
  `$defs` dump makes it echo the schema back and extract nothing. Use the
  compact hand-written `SCHEMA_JSON` hint in `io_assistant/extract/schema.py`.
- Do NOT format few-shot examples as fenced ```json blocks — it parrots every
  example verbatim. Use plain `INPUT: …\nOUTPUT: {compact json}` pairs
  (`_EXAMPLES` in `schema.py`).
- Keep an explicit "describe only this sentence, never copy an example" line in
  both `prompts/extract.txt` and `local.py`'s extract system prompt.
- Real-world accuracy on the fixture set is ~80–90% run-to-run, so
  `tests/test_extractor.py::test_extractor_against_fixtures` asserts a pass
  **rate** (≥ 0.75), not every case. If that drops, the light profile has
  regressed — bump to `quality`/`hybrid`.
Claude (the `anthropic` backend) handles either prompt shape fine.


## Embedder chain (Ollama is optional)

Anthropic has no embeddings API, so `Embedder` (`backend/embed.py`) is a chain,
picked by `[backend] embedder = "auto" | "ollama" | "builtin"` (default `auto`):

1. **Ollama** `nomic-embed-text` — tried first in `auto`; a connection failure
   marks it down for 60 s (`OllamaUnavailable`).
2. **Built-in** `backend/embed_builtin.py` — `fastembed` running the *same*
   `nomic-ai/nomic-embed-text-v1.5` (768-d, interchangeable vectors, no
   backfill needed when switching). Model (~520 MB) downloads once into
   `models_dir` (`~/.local/share/io/models`); `io doctor --fetch-embedder`
   pre-fetches. Set `builtin_embed_model` to the `-Q` variant for ~130 MB.
3. **Lexical** — if neither works, `embed_or_none` returns `None`; the resolver,
   `retrieve_subquery`, `writer`, `caption` and file search skip the vector
   branch (fuzzy + `pg_trgm` remain) and store `embedding = NULL`.
   `file_chunks.embedding` is NOT NULL, so file *indexing* fails until an
   embedder exists (the `IndexQueue` logs and moves on).
4. **Backfill** — `backend/backfill.py:EmbeddingBackfiller` (daemon thread,
   started in `create_app`) fills NULL embeddings on people/places/items/
   occasions/records every 5 min once an embedder is up.

`dev.ps1` / `scripts/setup.ps1` only start/pull Ollama when `provider !=
"anthropic"` or `embedder = "ollama"`.

## Local model choice — benchmarked 2026-12-12 (RTX 3060 Laptop 6 GB, 8 threads)

`light` = **`qwen3:4b-instruct-2507-q4_K_M`** (was llama3.2:3b); `quality` =
`qwen2.5:7b-instruct`. Measured on IO's own fixtures through `LocalBackend`,
Ollama 0.40, flash attention + q8_0 KV cache, `think: false`:

| model | size / on GPU | tok/s | route 25 | extract 6 | route ms | extract ms | tool-call probe (16k ctx) |
|---|---|---|---|---|---|---|---|
| qwen3:4b-instruct-2507 q4_K_M | 2.9 GB / 100% (3.9 GB @16k, 100%) | 71–80 | 25/25 | 6/6 | ~40 | ~1400 | 4/5, ~350 ms |
| qwen2.5:7b-instruct | 4.6 GB / 100% (5.5 GB @16k, 87%) | 46 | 25/25 | 6/6 | ~50 | ~3100 | 5/5, ~1100 ms |
| qwen3:8b | 5.7 GB / 84% (6.7 GB @16k, 71%) | 23 | 25/25 | 6/6 | ~170 | ~4300 | 5/5, ~2500 ms |

- 8B doesn't fit 6 GB: CPU spill makes it 3–6× slower and its phrase answer was
  wrong. 7B fits at the default context but spills at the 16k an agent loop needs.
- The 4B's one probe "miss" listed a folder before grepping it — reasonable.
  It also invented `/home/user/...` for `~`: the agent prompt must state the
  real home and Python expands `~` (see the system-access spec).
- Qwen3 hybrid models must get `think: false` (LocalBackend sends it always),
  or every JSON call pays for a hidden reasoning pass.
- VRAM budget with voice: `whisper-stream` large-v3-turbo (~1.5 GB) + 4B @16k
  (~3.9 GB) ≈ 5.4 GB — fits, barely. Whisper is CPU-only on this machine today
  (`_pick_device` probes `torch`, absent; system CUDA 13 without cuDNN).
- `questions_plan.json` holds parser fixtures, not model targets — don't score
  model plans against it.

## This machine's setup (2026-12-13)
`config.toml` sets `embedder = "builtin"`: fastembed nomic-embed-text v1.5 on the
CPU (27 ms/text, cosine 1.0 vs Ollama's vectors, so stored embeddings are
unchanged). Ollama then only ever holds the instruct model — before, every
memory query evicted Qwen (embed 2.7 s + chat reload 4.4 s). The instruct model
is warmed at launch and released on close (`rules/resource-budget.md`). Every
local call uses the agent `num_ctx`, so chat and agent never force a reload.
IO's voice: `prompts/persona.txt`, prepended to voiced prompts only (see
`agent-loop.md`).
