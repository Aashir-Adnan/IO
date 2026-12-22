<div align="center">

# IO

**A private assistant that lives on your computer and remembers for you.**

[![Latest release](https://img.shields.io/github/v/release/Aashir-Adnan/IO?include_prereleases&label=download&color=7c3aed)](https://github.com/Aashir-Adnan/IO/releases)
[![Release build](https://img.shields.io/github/actions/workflow/status/Aashir-Adnan/IO/release.yml?label=installers)](https://github.com/Aashir-Adnan/IO/actions/workflows/release.yml)
![Windows and Linux](https://img.shields.io/badge/runs%20on-Windows%20%7C%20Linux-3b0764)
![Local first](https://img.shields.io/badge/your%20data-stays%20local-111827)

<img src="docs/media/demo.webp" width="860" alt="IO's home screen with a violet black hole, clock, to-do, weather and time-zone widgets. Someone types 'What's on my plate this week?'; IO searches its memory and answers with coffee with Maya, dry cleaning, car insurance and calling Mom, plus a card of the open tasks.">

<sub>▶ <a href="docs/media/hype/io-hype.mp4"><b>Watch the 20-second launch film</b></a> · <i>Nothing escapes.</i></sub>

</div>

You tell IO things ("I had coffee with Maya, she just started at the library",
"remind me to renew the car insurance on Friday") and ask about them later. It
keeps a to-do list, answers questions about your files, and can look through
folders you allow. The model, the database and your memories all stay on your
machine. It only goes online for features you turn on.

## What it does today

- **Memory.** It remembers people, places, items, events, tasks and notes, and
  asks before saving anything it isn't sure about. Ask "who did I have coffee
  with today?" and it answers from what it stored.
- **To-do and home screen.** Tasks with due dates, plus widgets for the to-do
  list, the day's agenda, weather, time zones and Gmail "Important" (sender and
  subject only).
- **Files.** A library of folders you register. You can ask "what does my lease
  say about pets?" or "open the Hunza trip folder" to see the photos and videos.
- **Computer access.** IO can search and read files to answer a task. It asks
  once per folder before changing anything, and `io agent-undo` reverses its
  changes.
- **Voice.** Speech-to-text with faster-whisper and text-to-speech with Kokoro
  (four voices, speed and volume in Settings → Voice), both local. The voice is
  a one-time ~330 MB download; until then IO answers in text.
- **Optional:** web answers through your own SearXNG, memory sync through your
  own Google Drive or a folder, and an Android app (`phone/`).

<img align="right" src="docs/media/home.png" width="320" alt="IO's home screen: clock, the day's agenda, to-do, weather and time-zone widgets, and the ask bar.">

The model (local Qwen3 4B through Ollama by default, or Anthropic's Claude if
you opt in) is only used to understand and phrase. SQL, dates, matching
"Sarah" to the right person, filtering and ranking are all ordinary Python, so
a smaller model can understand less but can't corrupt your data.

<br clear="right">

## System requirements

| | Minimum | Recommended |
|---|---|---|
| OS | Windows 10/11 64-bit, or Linux x86_64 (glibc) | |
| RAM | 8 GB | 16 GB or more |
| GPU | none (runs on the CPU, slower replies) | NVIDIA with 6 GB VRAM |
| Disk | ~10 GB free | |

The default local model needs about 3–4 GB of RAM or VRAM while it answers.
Streaming voice (`whisper-stream`) is best on a GPU; without one the installers
switch to batch Whisper. macOS isn't supported yet.

## Install from a release

Download the file for your system from
[Releases](https://github.com/Aashir-Adnan/IO/releases). Setup is a wizard
that lists each download, with its source and size, before it starts. It asks
before installing any third-party software. The installer itself is small, but
setup downloads about 4.5 GB in total (Python, packages, the database image and
the models).

**Windows.** Run `IO-<version>-windows-x64-setup.exe`. It installs for your
user only, with no admin rights, into `%LOCALAPPDATA%\Programs\IO`. A console
window shows the dependency step. If Docker Desktop or Ollama is missing, setup
offers to install it. Docker Desktop needs admin rights and usually a restart.
The installer isn't code-signed yet, so SmartScreen may warn about an "unknown
publisher". Click "More info", then "Run anyway".

**Linux.** From a terminal:

```bash
sh IO-<version>-linux-x86_64.run
```

This installs IO to `~/.local/share/io-app` and adds "IO" to your app menu.
`io-desktop` starts it and `io-uninstall` removes it. If Docker or Ollama is
missing, the installer offers your distribution's packages (or Ollama's
official script) and uses `sudo` only for those. Run it with `--help` for the
unattended options.

Installed copies check GitHub for a newer release. When one is out, you can
update from **Account → Updates**: IO downloads the installer, checks its
SHA-256, backs up the database and reopens. Your settings and data are kept.

**Phone app (Android).** Download `IO-<version>-android.apk` from the
[Releases page](https://github.com/Aashir-Adnan/IO/releases) and open
it on your phone (Android asks you to allow installs from your browser once).
Then in IO go to Settings → Pair phone and scan the QR with the app. The QR
only pairs an app that's already installed; it doesn't download it.

## Install from source

You need `git`, [uv](https://docs.astral.sh/uv/), Docker (with Compose) and
[Ollama](https://ollama.com). Then:

```bash
git clone https://github.com/Aashir-Adnan/IO.git
```

```bash
cd IO && ollama pull qwen3:4b-instruct-2507-q4_K_M
```

**Linux:**

```bash
./dev.sh up
```

The window opens straight away on a waiting screen while the database, model
and search start behind it. Closing it stops everything. `./dev.sh install`
adds an "IO" app-menu entry and `io-desktop`. Other verbs: `serve` (no window),
`down`, `status`, `logs`, `doctor` and `test`.

**Windows (PowerShell):**

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
.\dev.ps1 up
```

`dev.ps1` takes the same verbs, plus `build` and `install` for a desktop
shortcut. A source checkout updates itself from git (`git pull` + `uv sync`)
through the same **Update** button.

## Privacy

There's no telemetry, no analytics and no CDN. Fonts and scripts are bundled.
Your database and embeddings never leave the machine. Without extra settings,
IO only goes online to check for a newer version: a `git fetch` for source
checkouts, or a download of `latest.json` from GitHub Releases for installs.
You can turn that off in the Account panel.

Everything else only happens once you turn it on:

| Feature | What leaves the machine |
|---|---|
| Anthropic backend (`provider = "anthropic"` / `"hybrid"`) | Your messages (and file text IO reads for you) go to `api.anthropic.com`, using your own key from the environment |
| Soniox speech-to-text | Microphone audio goes to Soniox |
| Web answers | Searches go to your own SearXNG container, then IO fetches the result pages directly |
| Memory sync (Google Drive) | Your memories go to IO's hidden app folder in *your* Drive |
| Weather widget | The city name or coordinates go to Open-Meteo |
| Gmail widget | Only sender, subject and date are read, never message bodies. If you connect Gmail, IO can also draft and send mail from chat, and every send waits for your Allow |
| Phone access (`remote_token`) | The phone app can reach IO over your own network, with a token |
| First use of local models | One-time downloads from Hugging Face and ollama.com |

The full list is in [`.claude/rules/local-first.md`](.claude/rules/local-first.md).

## Configuration

Most settings are in IO under **Account → IO configuration**: your name, the
model (local, Anthropic or hybrid), the local profile (`light` or `quality`),
computer access, the file library, web answers, sync, update checks and
speech-to-text. They take effect the next time IO opens.

Everything else is in `config.toml`, which explains each option inline. Put
your own changes in `config.local.toml` next to it. That file wins over
`config.toml` and is kept across updates, and the Account panel writes to it
too. Secrets such as `ANTHROPIC_API_KEY` and `SONIOX_API_KEY` go in your
environment or a `.env` file, never in the config. Where the files are:

- **Windows install:** `%LOCALAPPDATA%\Programs\IO\`
- **Linux install:** `~/.local/share/io-app/`
- **Source checkout:** the repo root

## Troubleshooting

Start with `io doctor`. It checks Postgres, pgvector, the model, embeddings,
Whisper and the Kokoro voice, and says what's missing:

- **Source checkout:** `./dev.sh doctor` or `.\dev.ps1 doctor`
- **Linux install:** `cd ~/.local/share/io-app && .venv/bin/io doctor`
- **Windows install:** `.venv\Scripts\io.exe doctor`, run from the install folder

| Problem | Fix |
|---|---|
| "Docker Desktop isn't running" on the waiting screen | Start Docker. On Linux: `sudo systemctl start docker`. If you were just added to the `docker` group, log out and back in once. |
| "Ollama isn't running" | Linux: `sudo systemctl start ollama`. Windows: start Ollama from the Start menu. |
| "The model … isn't installed" | `ollama pull qwen3:4b-instruct-2507-q4_K_M` |
| Slow replies, or the machine feels sluggish | Keep the `light` profile. A GPU helps the most. Without one, switch speech-to-text to `whisper`. |
| Nothing happens when you open IO | It may already be running: a second launch only brings the existing window forward. Logs are in `~/.local/share/io/desktop.log` (Linux install), `.io-dev/` (source checkout) or `%USERPROFILE%\.local\share\io\setup.log` (Windows setup). |
| An update failed | IO reopens the version you had. The log is `~/.local/share/io/update.log`, and the database backup taken before the update is in `~/.local/share/io/backups/`. |

## Development

```bash
./dev.sh test
```

This runs `uv run pytest` against a separate `io_test` database. The database
is never mocked. Tests that need live services skip by default; turn them on
with `IO_OLLAMA_TESTS`, `IO_ANTHROPIC_TESTS`, `IO_VOICE_TESTS`,
`IO_BUILTIN_EMBED_TESTS` or `IO_UI_TESTS`. The design specs are in
`docs/superpowers/specs/`, including
[the release installers](docs/superpowers/specs/2026-12-13-release-installers-design.md).

## Licence

There's no licence file yet, so default copyright applies: ask the author before
reusing the code. Bundled fonts and scripts under `frontend/vendor/` keep their
own licences.
