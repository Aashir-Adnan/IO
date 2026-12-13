# Rule: resource budget

The default ("light") profile must leave the laptop usable during normal work.
LocalBackend enforces: on-demand model loading (no preload), short Ollama
keep_alive, OLLAMA_MAX_LOADED_MODELS=1, OLLAMA_NUM_PARALLEL=1, num_thread capped
at (physical cores - 2). The "quality" profile is opt-in and may make the machine
sluggish during a call.

**Launch readiness (user decision, 2026-12-13).** The user wants IO ready the
moment it opens, so `io run` loads the instruct model during the waiting
screen (`bootstrap.ensure_models` → `LocalBackend.warm`), keep_alive is 15m
while IO is in use, and closing the window unloads it at once
(`LocalBackend.release`). This is the one sanctioned preload: only for the
windowed app, one model, released on exit. Every local call uses the same
`num_ctx` (Ollama reloads the model whenever it changes).
