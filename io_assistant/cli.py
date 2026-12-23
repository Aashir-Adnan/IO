from __future__ import annotations

import typer

from io_assistant._env import load_env_once
from io_assistant.config import load_config

load_env_once()  # pick up repo-root .env before any command reads os.environ
from io_assistant.db.base import make_engine, make_session_factory
from io_assistant.orchestrator import Orchestrator, PendingStore

app = typer.Typer(help="io — personal knowledge assistant")


@app.command()
def store(text: str) -> None:
    """Store an utterance."""
    config = load_config()
    engine = make_engine(config.database_url)
    factory = make_session_factory(engine)
    try:
        res = Orchestrator(config, session_factory=factory).handle(text)
    finally:
        engine.dispose()
    print(res.message)


@app.command()
def repl() -> None:
    """Interactive loop."""
    config = load_config()
    engine = make_engine(config.database_url)
    factory = make_session_factory(engine)
    orch = Orchestrator(config, session_factory=factory)
    # A gated store held verbatim (utterance id + extraction) for replay.
    pending_store: PendingStore | None = None
    try:
        while True:
            try:
                line = input("> ")
            except (EOFError, KeyboardInterrupt):
                print()
                break
            stripped = line.strip()
            if stripped.lower() in {"exit", "quit"}:
                break
            if not stripped:
                continue

            is_confirm = pending_store is not None and stripped.lower() in {"y", "yes"}

            if is_confirm:
                # Replay the held extraction — no re-route, no re-extract,
                # no second utterance row.
                res = orch.handle(pending_store.text, pending=pending_store)
            else:
                res = orch.handle(stripped)

            print(res.message)
            pending_store = res.pending
    finally:
        engine.dispose()


@app.command()
def serve() -> None:
    """Run the local FastAPI service (no window)."""
    from io_assistant.service.bootstrap import BootstrapError, ensure_database
    from io_assistant.service.runner import run_service

    config = load_config()
    try:
        ensure_database(config)
    except BootstrapError as e:
        print(e.message)
        raise typer.Exit(1)
    print(f"io service on http://{config.service.host}:{config.service.port}")
    run_service(config, block=True)


@app.command()
def run() -> None:
    """Open the desktop window, starting the service only if one isn't up.

    The window opens at once on a waiting screen; the database (container +
    migrations), the local model server and web search come up concurrently
    behind it, then the service starts and the window loads the app.
    """
    import httpx

    from io_assistant.service.runner import open_window, run_service
    from io_assistant.service.singleton import (
        acquire_single_instance, surface_running_instance)

    config = load_config()
    inst = acquire_single_instance()
    if inst is None:
        surface_running_instance(config)
        raise SystemExit(0)

    with inst:
        base = f"http://{config.service.host}:{config.service.port}"
        url = f"{base}/app/"
        fs = config.ui.fullscreen

        try:
            already = bool(httpx.get(f"{base}/health", timeout=1).json().get("ok"))
        except Exception:
            already = False
        if already:
            open_window(url, fullscreen=fs)
            return

        # A checkout updates itself here, before the window and only when no
        # IO is running (never mid-use). Re-exec so the new code is what runs.
        from io_assistant.updates.auto import run_at_launch
        if run_at_launch(config).status == "updated":
            import os
            import sys
            os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])

        started = {}

        def boot(report):
            from io_assistant.service.bootstrap import (
                ensure_database, ensure_models, ensure_searxng)
            from io_assistant.service.lifecycle import run_concurrently

            run_concurrently(
                {"database": lambda: ensure_database(config),
                 # Ollama up AND the model loaded: the first message is warm
                 "models": lambda: ensure_models(config),
                 "search": lambda: ensure_searxng(config)},
                optional={"search"},   # web search may catch up later
                report=report)
            report("service", "start")
            started["server"], started["thread"] = run_service(config, block=False)
            report("service", "done")

        try:
            open_window(url, fullscreen=fs, boot=boot,
                        ollama_url=config.backend.ollama_url)
        finally:
            server = started.get("server")
            if server is not None:
                from io_assistant.service.lifecycle import stop_concurrently

                def stop_service():
                    server.should_exit = True
                    # workers stop together (one shared 2 s deadline)
                    started["thread"].join(timeout=3)

                def release_model():
                    # IO is closing: free the GPU/RAM now, not after keep_alive
                    from io_assistant.backend.local import LocalBackend
                    LocalBackend(config).release()

                stop_concurrently([stop_service, release_model], timeout=3.5)


@app.command()
def listen(passive: bool = typer.Option(None, help="hands-free VAD mode")) -> None:
    """Voice: speak to io, hear the answer."""
    from io_assistant.voice.client import ServiceClient
    from io_assistant.voice.loop import VoiceLoop

    config = load_config()
    base = f"http://{config.service.host}:{config.service.port}"
    client = ServiceClient(base)
    if not client.health():
        print(f"io service not reachable at {base} — run `io serve` first.")
        raise typer.Exit(1)
    vh = client.voice_health()
    if not (vh.get("whisper") and vh.get("tts")):
        print(f"voice not ready: {vh.get('reason') or vh.get('tts_note')}"
              " (Settings → Voice has the one-time download)")
        raise typer.Exit(1)
    loop = VoiceLoop(config, client=client)
    use_passive = config.capture.passive if passive is None else passive
    (loop.run_passive if use_passive else loop.run_push_to_talk)()


@app.command()
def doctor(
    fetch_embedder: bool = typer.Option(
        False, "--fetch-embedder",
        help="Download the built-in embedder model now (no Ollama needed)."),
    fetch_voice: bool = typer.Option(
        False, "--fetch-voice",
        help="Download IO's speaking voice (Kokoro, ~330 MB) now."),
    fetch_wake: bool = typer.Option(
        False, "--fetch-wake",
        help="Download the small speech check for the Hey IO wake word (~78 MB) now."),
) -> None:
    """Check the local stack (Postgres, pgvector, models, Whisper, the Kokoro voice)."""
    from io_assistant import doctor as d

    config = load_config()
    if fetch_embedder:
        print(d.fetch_embedder(config))
    if fetch_voice:
        print(d.fetch_voice(config))
    if fetch_wake:
        print(d.fetch_wake(config))
    checks = d.run_checks(config)
    print(d.format_report(checks))
    raise typer.Exit(0 if all(c.ok for c in checks) else 1)


@app.command()
def update(
    check_: bool = typer.Option(False, "--check", help="Fetch and report whether an update is available."),
    localize: bool = typer.Option(False, "--localize", help="Move your config.toml edits into config.local.toml."),
) -> None:
    """Check the git remote for a newer IO (the app applies it from Settings → Updates)."""
    from io_assistant.updates import check as ck
    from io_assistant.updates import localize as lz
    from io_assistant.updates import release as rel

    config = load_config()
    info = rel.read_install(rel.install_root())
    if info is not None and not localize:
        s = rel.check_release(info, config.updates.manifest_url)
        if s.error:
            print(f"Couldn't check for updates: {s.error}")
            raise typer.Exit(1)
        print(f"IO {s.latest} is available (you have {s.version}). Update from the app."
              if s.available else f"IO is up to date ({s.version}).")
        return
    repo = ck.find_repo(config)
    if repo is None:
        print("No git checkout found (set [updates] repo_dir).")
        raise typer.Exit(1)
    if localize:
        moved = lz.split_local(repo)
        print("Moved your settings into config.local.toml." if moved
              else "Nothing to move.")
        return
    s = ck.check(repo, config.updates.remote, config.updates.branch)
    if s.error:
        print(f"Couldn't check for updates: {s.error}")
        raise typer.Exit(1)
    if not s.available:
        print(f"IO is up to date ({s.branch} @ {s.sha}).")
        return
    print(f"{s.behind} new commit(s) on {s.branch}:")
    for subj in s.subjects:
        print(f"  - {subj}")


@app.command("list")
def list_(name: str = typer.Argument(None)) -> None:
    """List your tracked lists, or the items in one."""
    config = load_config()
    engine = make_engine(config.database_url)
    factory = make_session_factory(engine)
    try:
        with factory() as s:
            if name is None:
                from sqlalchemy import func, select

                from io_assistant.db import models as m
                rows = s.execute(
                    select(m.Collection).order_by(m.Collection.created_at)
                ).scalars().all()
                if not rows:
                    typer.echo("No lists yet.")
                for c in rows:
                    base = select(func.count()).select_from(m.Record).where(
                        m.Record.kind == c.kind_slug
                    )
                    open_count = s.execute(base.where(m.Record.status == "open")).scalar_one()
                    done_count = s.execute(base.where(m.Record.status == "done")).scalar_one()
                    noun = f" — {c.item_noun}" if c.item_noun else ""
                    typer.echo(f"{c.kind_slug}{noun} ({open_count} open, {done_count} done)")
            else:
                from io_assistant.collections.registry import resolve_collection
                c = resolve_collection(s, name)
                if c is None:
                    typer.echo(f"No list matching '{name}'.")
                    raise typer.Exit(1)
                from sqlalchemy import select

                from io_assistant.db import models as m
                rows = s.execute(
                    select(m.Record)
                    .where(m.Record.kind == c.kind_slug)
                    .order_by((m.Record.status == "done").asc(), m.Record.title)
                ).scalars().all()
                if not rows:
                    typer.echo(f"Nothing in {c.name} yet.")
                for r in rows:
                    mark = "x" if r.status == "done" else " "
                    typer.echo(f"[{mark}] {r.title}")
    finally:
        engine.dispose()


@app.command()
def agent(goal: list[str],
          yes: bool = typer.Option(False, "--yes", help="approve every folder grant without asking")):
    """Run a multi-step task over your files. Changes ask once per folder."""
    config = load_config()
    if not config.agent.enabled:
        typer.echo("The agent is disabled. Set [agent].enabled = true in config.toml.")
        raise typer.Exit(1)
    from io_assistant.agent import build_agent
    from io_assistant.backend.factory import build_backend

    def show(step):
        mark = "ok " if step.ok else "err"
        if step.ok and step.name in {"write_file", "edit_file", "make_dir", "move", "copy", "delete"}:
            typer.echo(f"  [{mark}] {step.summary}")
            return
        arg = next(iter(step.args.values()), "") if step.args else ""
        typer.echo(f"  [{mark}] {step.name} {arg}")

    engine = make_engine(config.database_url)
    try:
        with make_session_factory(engine)() as s:
            loop = build_agent(config, s, build_backend(config), on_step=show)
            res = loop.run(" ".join(goal))
            while res.status == "paused":
                p = res.pending
                if p.kind == "access":
                    typer.echo(f"\n  IO needs access to {p.folder} ({p.detail})")
                    ok = yes or typer.confirm("  Allow IO to work there for this task?", default=False)
                    res = loop.resume(approve=ok)
                    continue
                typer.echo(f"\n  IO wants to change files in {p.folder}")
                typer.echo(f"  first: {p.detail}")
                ok = yes or typer.confirm("  Allow changes there for this task?", default=False)
                res = loop.resume(approve=ok)
            s.commit()
        typer.echo("")
        typer.echo(res.answer)
        if res.status != "done":
            typer.echo(f"\n(stopped: {res.status} after {len(res.steps)} steps)")
        if res.grants and res.run_id is not None:
            typer.echo(f"\n(undo these changes with: io agent-undo {res.run_id})")
    finally:
        engine.dispose()


@app.command("agent-runs")
def agent_runs(limit: int = typer.Option(10, help="how many recent runs")):
    """List recent agent runs (newest first)."""
    from sqlalchemy import func, select

    from io_assistant.db import models as m
    config = load_config()
    engine = make_engine(config.database_url)
    try:
        with make_session_factory(engine)() as s:
            writes = (select(m.AgentStep.run_id, func.count().label("n"))
                      .where(m.AgentStep.undo.is_not(None)).group_by(m.AgentStep.run_id)
                      .subquery())
            rows = s.execute(
                select(m.AgentRun, func.coalesce(writes.c.n, 0))
                .outerjoin(writes, writes.c.run_id == m.AgentRun.id)
                .order_by(m.AgentRun.id.desc()).limit(limit)).all()
            for run, n in rows:
                when = run.started_at.astimezone().strftime("%Y-%m-%d %H:%M")
                tag = " (undone)" if run.undone_at else (f" ({n} changes)" if n else "")
                typer.echo(f"{run.id:>5}  {when}  {run.status:<7} {run.goal[:60]}{tag}")
    finally:
        engine.dispose()


@app.command("agent-undo")
def agent_undo(run_id: int):
    """Reverse the file changes an agent run made (newest first)."""
    from io_assistant.agent.undo import UndoError, undo_run
    config = load_config()
    engine = make_engine(config.database_url)
    try:
        with make_session_factory(engine)() as s:
            try:
                rep = undo_run(s, run_id)
            except UndoError as e:
                typer.echo(str(e))
                raise typer.Exit(1)
            s.commit()
        for line in rep.done:
            typer.echo(f"  {line}")
        for line in rep.conflicts:
            typer.echo(f"  skipped: {line}")
        if not rep.done and not rep.conflicts:
            typer.echo("That run changed no files.")
    finally:
        engine.dispose()


files_app = typer.Typer(help="register and search local files")
app.add_typer(files_app, name="files")


def _files_ctx():
    config = load_config()
    if not config.files.enabled:
        typer.echo("Files are disabled. Set [files].enabled = true in config.toml.")
        raise typer.Exit(1)
    engine = make_engine(config.database_url)
    factory = make_session_factory(engine)
    from io_assistant.backend.factory import build_backend
    from io_assistant.backend.embed import Embedder
    from io_assistant.files.paths import AccessGate
    from io_assistant.files.store import FileIndex
    from io_assistant.files.index import FileIndexer

    backend = build_backend(config)
    embedder = Embedder(config)
    return (
        config, engine, factory, AccessGate(config.files),
        FileIndex(factory),
        FileIndexer(embedder, backend, config.files, config.resolver),
        backend, embedder,
    )


@files_app.command("add")
def files_add(path: str, no_index: bool = typer.Option(False, "--no-index")):
    """Register a file or folder and index it."""
    config, engine, factory, gate, index, indexer, backend, embedder = _files_ctx()
    from pathlib import Path
    try:
        with factory() as s:
            target = gate.resolve(path)
            res = index.register(s, target, gate, config.files)
            s.commit()
            typer.echo(f"registered {target} — {res.discovered} file(s)")
            if not no_index:
                for node in index.stale(s):
                    indexer.index_path(s, Path(node.path), gate=gate)
                s.commit()
                typer.echo("indexed.")
    finally:
        engine.dispose()


@files_app.command("list")
def files_list():
    """List registered roots."""
    config, engine, factory, gate, index, *_ = _files_ctx()
    try:
        with factory() as s:
            for r in index.roots(s):
                typer.echo(f"{r.kind:4} {r.path}")
    finally:
        engine.dispose()


@files_app.command("reindex")
def files_reindex(
    path: str = typer.Argument(None),
    all_stale: bool = typer.Option(False, "--all-stale"),
):
    """Re-index stale files."""
    config, engine, factory, gate, index, indexer, *_ = _files_ctx()
    from pathlib import Path
    try:
        with factory() as s:
            for node in index.stale(s):
                indexer.index_path(s, Path(node.path), gate=gate, force=bool(path))
            s.commit()
        typer.echo("reindexed stale files.")
    finally:
        engine.dispose()


@files_app.command("forget")
def files_forget(path: str):
    """Unregister a path from the index (files on disk are untouched)."""
    config, engine, factory, gate, index, *_ = _files_ctx()
    typer.confirm(f"Unregister {path} from the index?", abort=True)
    try:
        with factory() as s:
            n = index.forget(s, gate.key(gate.resolve(path)))
            s.commit()
        typer.echo(f"forgot {n} node(s).")
    finally:
        engine.dispose()


@files_app.command("search")
def files_search(query: list[str]):
    """Search indexed files and print the answer."""
    import datetime as dt

    config, engine, factory, gate, index, indexer, backend, embedder = _files_ctx()
    from io_assistant.files.search import FileSearcher

    q = " ".join(query)
    try:
        with factory() as s:
            from io_assistant.resolve.dates import local_now

            ans = FileSearcher(
                embedder, backend, config.files, config.resolver
            ).search(s, q, local_now(), gate=gate)
            s.commit()
        typer.echo(ans.text)
        for h in ans.hits:
            typer.echo(f"  - {h.path}  ({h.why})")
    finally:
        engine.dispose()


@files_app.command("status")
def files_status():
    """Show index counts."""
    config, engine, factory, gate, index, *_ = _files_ctx()
    try:
        with factory() as s:
            d = index.status_summary(s)
        typer.echo(
            f"{d['indexed']}/{d['total']} indexed, {d['stale']} stale, "
            f"{d['errors']} errors"
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    app()
