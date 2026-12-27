from __future__ import annotations
import logging
import os
import tomllib
from os.path import expanduser
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ValidationError, field_validator

_log = logging.getLogger(__name__)

class ConfigError(Exception):
    pass

PROFILE_DEFAULTS = {
    "light":   {"instruct_model": "qwen3:4b-instruct-2507-q4_K_M", "whisper_model": "base"},
    "quality": {"instruct_model": "qwen2.5:7b",   "whisper_model": "small"},
}

class BackendConfig(BaseModel):
    # IO only runs local models (Ollama, plus the in-process embedder). The
    # old `provider` / `anthropic_model` keys were removed 2026-12-22; see
    # _drop_legacy_backend_keys.
    profile: Literal["light", "quality"]
    # "auto": one combined route+extract+plan call on local "quality", the
    # tuned two-step on local "light". "combined" / "split" force it. Parse
    # failure always falls back to split.
    decide: Literal["auto", "combined", "split"] = "auto"
    ollama_url: str
    ollama_keep_alive: str
    instruct_model: str
    embed_model: str
    num_thread: int
    # "auto": Ollama when reachable, else the in-process fastembed model (same
    # nomic-embed-text v1.5, 768-d, so vectors are interchangeable).
    embedder: Literal["auto", "ollama", "builtin"] = "auto"
    builtin_embed_model: str = "nomic-ai/nomic-embed-text-v1.5"
    models_dir: str = "~/.local/share/io/models"

class ResolverConfig(BaseModel):
    fuzzy_threshold: int
    vector_similarity_threshold: float
    confidence_gate_threshold: float

class QueryConfig(BaseModel):
    # Recall is by confidence, not by count: every memory whose match is at
    # least this strong is recalled (cosine similarity, 0-1, of the question
    # to the memory). Structured matches and overdue tasks are always kept.
    # Measured with nomic-embed-text: relevant rows sit at 0.33-0.80 (median
    # 0.51), unrelated ones at 0.21-0.61 (median 0.36, p95 0.44).
    min_score: float = 0.45
    # Share of agent.num_ctx (x ~3 chars/token) the recalled rows may take in
    # the phrasing prompt; a safety ceiling only, applied after the threshold.
    ctx_fraction: float = 0.5

class CacheConfig(BaseModel):
    """Response caches (io_assistant/cache.py): route decisions, question
    embeddings and read-only memory answers. `enabled = false` is the off switch."""
    enabled: bool = True
    route_size: int = 256
    embed_size: int = 512
    answer_size: int = 64

class ServiceConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    frontend_dir: str | None = None
    # "" (default): unchanged, loopback-only, no auth. Set both this AND host
    # to a reachable interface (e.g. your Tailscale IP) to let another of your
    # own devices — the phone app — call this service. See
    # rules/local-first.md case 11.
    remote_token: str = ""
    # An extra address to listen on besides `host` (e.g. your Tailscale IP),
    # so the desktop window stays on loopback while the phone reaches this one.
    # Bound only when remote_token is set. Settings → Pair phone writes both to
    # config.local.toml.
    remote_host: str = ""

class VoiceConfig(BaseModel):
    # IO speaks with Kokoro (Settings → Voice writes these to config.local.toml;
    # ranges are checked in speak/studio.py; see .claude/knowledge/voice.md).
    # Keys from older versions (engine, tts_voice, pitch, noise_scale, ...) are
    # ignored on load, and a voice that no longer exists maps to the default.
    speak_in_app: bool = False
    speed: float = 1.0
    volume: float = 1.0
    kokoro_voice: str = "af_heart"
    kokoro_dir: str = "~/.local/share/io/kokoro"
    # Voice input stops by itself after this many seconds of quiet once you have
    # spoken (the text waits in the ask box for you to send). 0 = never.
    silence_stop_s: float = 1.2
    # Hands-free: that silence also sends what you said. Stop/Send/Cancel stay as overrides.
    auto_send: bool = True
    # Spectral-gate noise suppression on the speech-to-text audio (numpy, no model).
    denoise: bool = True

    @field_validator("kokoro_voice", mode="before")
    @classmethod
    def _known_voice(cls, v):
        from io_assistant.speak.studio import DEFAULT_VOICE, VOICE_IDS

        return v if v in VOICE_IDS else DEFAULT_VOICE

    @field_validator("speed", "volume", mode="before")
    @classmethod
    def _sane_number(cls, v, info):
        from io_assistant.speak.studio import BY_KEY

        spec = BY_KEY[info.field_name]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
            return spec.default
        return min(spec.hi, max(spec.lo, float(v)))

    # Speech-to-text mode:
    #   "whisper"        local, batch — transcribes when you stop talking.
    #   "whisper-stream" local, real-time — a rolling faster-whisper loop emits
    #                    words + corrections as you speak. Loads a ~1.5 GB
    #                    model and pins the GPU during a call (best on a GPU;
    #                    on CPU it lags). Fully offline.
    #   "soniox"         cloud, real-time — needs SONIOX_API_KEY (see
    #                    rules/local-first.md). Falls back to "whisper" if unset.
    stt_provider: Literal["whisper", "whisper-stream", "soniox"] = "whisper"
    soniox_model: str = "stt-rt-v5"
    whisper_stream_model: str = "small"

    @property
    def soniox_api_key(self) -> str | None:
        return os.environ.get("SONIOX_API_KEY") or None

    @property
    def stt_streaming(self) -> bool:
        if self.stt_provider == "whisper-stream":
            return True
        return self.stt_provider == "soniox" and bool(self.soniox_api_key)

class CaptureConfig(BaseModel):
    hotkey: str = "<ctrl>+<alt>+space"
    passive: bool = False
    sample_rate: int = 16000
    vad_aggressiveness: int = 2

class UiConfig(BaseModel):
    name: str = ""            # greeting name; "" -> the OS user at read time
    warmth: bool = True       # short warm closer after saved/done replies (warmth.py)
    fullscreen: bool = True
    auto_speak: Literal["voice", "always", "never"] = "always"   # typed, voice and wake replies
    typing_cps: int = 45
    min_think_ms: int = 600
    # per-planet looks for the galaxy map (overrides only; local, never synced)
    galaxy_themes: str = "~/.local/share/io/galaxy.json"
    # small per-device UI flags (first-run tour seen); local, never synced
    prefs_path: str = "~/.local/share/io/ui.json"

class FilesConfig(BaseModel):
    enabled: bool = False
    allowlist_roots: list[str] = []
    max_file_bytes: int = 2_000_000
    index_extensions: list[str] = [
        ".txt", ".md", ".markdown", ".rst", ".pdf", ".docx", ".rtf",
        ".csv", ".tsv", ".json", ".yaml", ".yml", ".html", ".htm", ".xml", ".log",
        ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rb", ".rs",
        ".c", ".h", ".cpp", ".sh",
    ]
    media_extensions: list[str] = [
        ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".tiff",
        ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi",
    ]
    exclude_globs: list[str] = [
        "**/.git/**", "**/node_modules/**", "**/__pycache__/**", "**/.venv/**",
        "**/.env*", "**/*.env", "**/*.pem", "**/*.key", "**/id_rsa*",
        "**/*.kdbx", "**/*.ppk", "**/.ssh/**", "**/.aws/**", "**/.gnupg/**",
    ]
    chunk_tokens: int = 400
    chunk_overlap: int = 40
    max_chunks_per_file: int = 60
    max_files_per_registration: int = 5000
    retrieval_file_limit: int = 6
    follow_symlinks: bool = False
    thumbs_dir: str = "~/.local/share/io/thumbs"

class FacesConfig(BaseModel):
    """Offline face library (people grouping). Off by default; the master
    switch and the opted-in folders live in the database (toggled in the
    People view), these are only tunables. Everything is local."""
    models_dir: str = "~/.local/share/io/models/faces"
    crops_dir: str = "~/.local/share/io/faces"
    # quality filters: a junk face never reaches a cluster
    min_detect_score: float = 0.85     # YuNet confidence
    min_face_px: int = 60              # shorter side of the box, in source pixels
    min_sharpness: float = 15.0        # variance of the Laplacian of the 112px aligned face
    max_side: int = 1600               # photos are downscaled to this for detection
    # clustering (cosine similarity of SFace embeddings; SFace's own same-person
    # cut-off is 0.363). Evaluated in .claude/knowledge/faces.md.
    assign_threshold: float = 0.50     # face -> nearest cluster centroid
    merge_threshold: float = 0.60      # periodic centroid-to-centroid merge pass
    merge_every: int = 60              # faces assigned between merge passes
    min_group_faces: int = 2           # smaller groups sit under "other faces"
    # resource budget: duty-cycle throttle and thread cap
    throttle: float = 1.0              # sleep this many × the time a photo took
    threads: int = 0                   # 0 = (physical cores - 2), at least 1


class WakeConfig(BaseModel):
    """The "Hey IO" wake word: a small local detector that listens only while IO
    is running (see .claude/knowledge/wake-word.md, rules/local-first.md case 14).
    The on/off switch the user flips lives in ui.json; ``enabled`` here is the
    install-wide master (False = never opens the microphone)."""
    enabled: bool = True
    threshold: float = 0.5             # loose trigger; the confirm step does the rest
    confirm: bool = True               # Whisper tiny.en checks the last ~2 s on a trigger
    models_dir: str = "~/.local/share/io/models/wake"
    silence_ms: int = 2500             # a wake command auto-sends after this much quiet
    idle_unload_s: int = 300           # free the confirm model after this long unused
    threads: int = 2                   # cpu threads for the confirm model (bursts only)


class WebConfig(BaseModel):
    # Opt-in web-backed answers. Default engine is a self-hosted SearXNG in
    # IO's own Docker stack (localhost). A cloud provider is a deliberate
    # exception — see rules/local-first.md. enabled=false => general-knowledge
    # questions stay "unknown", exactly as before.
    enabled: bool = False
    provider: Literal["searxng", "none"] = "searxng"
    searxng_url: str = "http://localhost:8888"
    max_pages: int = 4
    fetch_bytes: int = 400_000
    news_ttl_min: int = 30
    fact_ttl_min: int = 360
    instant_ttl_min: int = 1440


class UpdatesConfig(BaseModel):
    # Self-update from the git remote (see rules/local-first.md, case 7).
    enabled: bool = True
    remote: str = "origin"
    branch: str = ""          # "" = the branch currently checked out
    interval_h: float = 6.0
    # Checkouts only: at launch, fast-forward a clean `main` (never anything
    # else) before the window opens. See updates/auto.py.
    auto_apply: bool = True
    repo_dir: str = ""        # "" = auto (source checkout, else CWD)
    # Installed builds (install.json present) check this release manifest
    # instead of git; "" = the URL the installer recorded in install.json.
    manifest_url: str = ""


class SyncConfig(BaseModel):
    # Memory sync across devices through the user's own Google Drive (appData
    # folder) or, for a folder, any directory (a OneDrive/Dropbox folder works).
    # Opt-in; see rules/local-first.md case 8 and the memory-sync spec.
    enabled: bool = False
    folder: str = ""           # set => sync through this directory instead of Drive
    client_id: str = ""        # your Google Cloud OAuth "Desktop app" client
    client_secret: str = ""    # not confidential for an installed app
    interval_s: float = 60.0


class DriveConfig(BaseModel):
    # Google Drive FILE access (fetch / upload the user's own files). Always opt-in
    # at runtime: nothing is contacted until "Connect Drive files" in Settings.
    # Uses the same user-supplied OAuth client as [sync]. See local-first.md case 14.
    download_dir: str = "~/Downloads/IO"   # where "get X from my Drive" saves by default
    upload_folder: str = "IO uploads"      # the Drive folder IO puts uploads in
    max_download_mb: int = 2048
    max_upload_mb: int = 2048


class AgentConfig(BaseModel):
    # The multi-step tool loop (system access). Opt-in. Reach is the same
    # AccessGate as [files]; see the 2026-12-12 system-access spec.
    enabled: bool = False
    max_steps: int = 24          # tool-calling rounds before the run stops
    max_wall_s: float = 300.0    # wall-clock budget for one run
    num_ctx: int = 16384         # Ollama context for agent calls
    tool_output_chars: int = 8000  # cap on one tool result sent to the model
    read_line_limit: int = 400   # default/max lines per read_file call
    max_matches: int = 100       # grep/glob result cap
    writes: bool = True          # offer write tools (each folder still needs a per-run grant)
    undo_keep_days: int = 7      # pre-images for undo are pruned after this
    copy_max_files: int = 5000   # files one copy call transfers; the rest continues with resume
    copy_max_bytes: int = 4_000_000_000   # largest tree one copy call will start
    edit_max_bytes: int = 64_000_000      # largest text file edit_file will load
    read_max_bytes: int = 1_000_000_000   # largest file read_file will stream by range


class ImporterConfig(BaseModel):
    # Model for imports (AI-export / pasted-summary). "" = backend.instruct_model.
    # Always a LOCAL Ollama model: imports never use the cloud backend.
    # A bigger model (e.g. "qwen3:8b") labels names better; it runs only while
    # an import does, in the background, and is unloaded 30 s after.
    model: str = ""


class ContextConfig(BaseModel):
    # Per-chat managed context: a running summary of older turns + the recent
    # turns (conversation/). The summary itself is deterministic and free; the
    # optional model-written "gist" is a polish that runs in the background,
    # only when IO is idle, and yields to the next chat turn at once.
    polish: bool = True
    polish_every: int = 6          # folded turns before a new gist is worth writing
    polish_idle_s: float = 20.0    # quiet time (no chat turn) before a polish may start
    pending_ttl_s: int = 600       # how long IO waits for the answer to its question


class CodingConfig(BaseModel):
    # Hand coding work on the user's git projects to Claude Code ("I want X
    # done on <project>"). Off by default; spec 2026-12-21-claude-code-handoff.
    enabled: bool = False
    # The model server Claude Code talks to. "ollama" = Ollama's Anthropic-
    # compatible API at base_url. (Route B, a llama.cpp proxy, would be a new
    # value here plus a launcher.)
    server: Literal["ollama"] = "ollama"
    base_url: str = "http://localhost:11434"
    model: str = "qwen3:4b-instruct-2507-q4_K_M"
    # Opt-in: the user's own Claude Code login (no base-URL override, no
    # --bare). The ONE path where project code leaves the machine.
    real_claude: bool = False
    claude_bin: str = "claude"
    max_minutes: float = 30.0
    # git repos are looked for this many folders below each reachable root
    search_depth: int = 3
    # extra Bash commands Claude Code may run, as prefixes ("make lint")
    extra_commands: list[str] = []
    data_dir: str = "~/.local/share/io/coding"


class Config(BaseModel):
    database_url: str
    embedding_dim: int
    backend: BackendConfig
    resolver: ResolverConfig
    query: QueryConfig = QueryConfig()
    cache: CacheConfig = CacheConfig()
    service: ServiceConfig = ServiceConfig()
    voice: VoiceConfig = VoiceConfig()
    capture: CaptureConfig = CaptureConfig()
    ui: UiConfig = UiConfig()
    files: FilesConfig = FilesConfig()
    web: WebConfig = WebConfig()
    updates: UpdatesConfig = UpdatesConfig()
    sync: SyncConfig = SyncConfig()
    drive: DriveConfig = DriveConfig()
    agent: AgentConfig = AgentConfig()
    importer: ImporterConfig = ImporterConfig()
    coding: CodingConfig = CodingConfig()
    faces: FacesConfig = FacesConfig()
    wake: WakeConfig = WakeConfig()
    context: ContextConfig = ContextConfig()

    @property
    def owner_name(self) -> str:
        """The user's own name — for resolving "me"/"I"/"my" in captions and
        queries. `ui.name`, else the OS user, else "" (no self tag)."""
        return (
            self.ui.name
            or os.environ.get("USERNAME")
            or os.environ.get("USER")
            or ""
        )

_WHISPER_BY_PROFILE = {"light": "base", "quality": "small"}

def whisper_model_for(profile: str) -> str:
    return _WHISPER_BY_PROFILE.get(profile, "base")

def _candidate_config_paths() -> list[Path]:
    return [
        Path("config.toml"),
        Path(os.path.expanduser("~/.config/io/config.toml")),
        Path(__file__).resolve().parent.parent / "config.toml",
    ]

def config_source(path: str | Path | None = None) -> Path:
    """The config.toml that load_config would read: explicit path, else the
    first of CWD / ~/.config/io / the bundled repo-root file that exists."""
    if path is not None:
        return Path(path)
    for p in _candidate_config_paths():
        if p.exists():
            return p
    return _candidate_config_paths()[-1]

def deep_merge(base: dict, over: dict) -> dict:
    """`over` wins; nested tables merge key by key."""
    out = dict(base)
    for k, v in over.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out

def _read_toml(p: Path) -> dict:
    try:
        return tomllib.loads(p.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"invalid TOML in {p}: {e}") from e

def _drop_legacy_backend_keys(backend: dict) -> None:
    """The Anthropic/hybrid backends are gone (2026-12-22): IO never sends
    your data to a third-party model API. A cloud provider in an old config
    fails validation rather than silently changing which model answers;
    `provider = "local"` and `anthropic_model` are no-ops, dropped with a
    warning."""
    provider = backend.pop("provider", None)
    if provider is not None and provider != "local":
        raise ConfigError(
            f'backend.provider = "{provider}" is no longer supported: IO only runs '
            f'local models. Remove the backend.provider line from config.toml '
            f'(and config.local.toml).')
    ignored = [f"backend.{k}" for k, v in (("provider", provider),
                                           ("anthropic_model", backend.pop("anthropic_model", None)))
               if v is not None]
    if ignored:
        _log.warning("config: ignoring removed key(s) %s (IO only runs local models)",
                     ", ".join(ignored))


def load_config(path: str | Path | None = None) -> Config:
    p = config_source(path)
    if not p.exists():
        raise ConfigError(f"config file not found: {p}")
    raw = _read_toml(p)
    # user overrides live in a gitignored file beside config.toml, so updates
    # can change the shipped defaults without touching them
    local = p.with_name("config.local.toml")
    if local.exists():
        raw = deep_merge(raw, _read_toml(local))

    # env overrides
    if env_db := os.environ.get("IO_DATABASE_URL"):
        raw["database_url"] = env_db

    backend = raw.get("backend", {})
    if isinstance(backend, dict):
        _drop_legacy_backend_keys(backend)

    # profile defaults override the file's instruct_model
    profile = backend.get("profile")
    if profile in PROFILE_DEFAULTS:
        backend["instruct_model"] = PROFILE_DEFAULTS[profile]["instruct_model"]

    try:
        cfg = Config.model_validate(raw)
    except ValidationError as e:
        raise ConfigError(str(e)) from e

    # The embedding dimension is fixed: the ORM/migration DDL is Vector(EMBED_DIM).
    # A mismatch otherwise surfaces only as an opaque pgvector insert failure.
    from io_assistant.db.models import EMBED_DIM

    if cfg.embedding_dim != EMBED_DIM:
        raise ConfigError(
            f"embedding_dim {cfg.embedding_dim} != db.models.EMBED_DIM "
            f"{EMBED_DIM}; changing the embedding dimension needs a migration "
            f"+ backfill (see .claude/rules/migrations.md)"
        )
    return cfg
