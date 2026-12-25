import { userBubble, ioBubble } from "../components/bubble.js";
import { renderCard } from "../components/card.js";
import { renderMarkdown } from "../vendor/markdown.js";
import { revealText } from "../typing.js";
import { Composer } from "../components/composer.js";
import { mountInspector } from "../components/inspector.js";
import { icon } from "../vendor/icons.js";
import { thoughtLabel, personaMode } from "../progress.js";
import { BlackHole } from "../components/blackhole.js";
import { titleAfter, provisionalTitle, errorLine } from "../turns.js";
import { personaState } from "../motion.js";
import { esc } from "../widgets/util.js";

let session = { recalls: 0, writes: 0 };

// Nexus in the conversation header mirrors the turn: thinking → researching
// (web / memory / files) → replying (speaking) → standby.
let persona = null;
// #win[data-persona] lets motion.css react (status word, clock weight)
const setPersona = (m) => { if (persona) persona.setMode(m); personaState(m); };

export async function mount(root, ctx) {
  root.innerHTML = `
    <section class="convo">
      <div class="convo-main">
        <div class="convo-head">
          <span class="ch-orb"></span>
          <span class="ch-title"></span>
          <span class="ch-meta lbl"></span>
        </div>
        <div class="thread" id="thread"></div>
        <div class="convo-composer"></div>
      </div>
      <aside class="inspector-slot" id="inspector"></aside>
    </section>`;


  persona?.destroy();
  persona = BlackHole(root.querySelector(".ch-orb"),
    { variant: "nexus", mode: "standby", fill: true, transparent: true });
  const titleEl = root.querySelector(".ch-title");
  const metaEl = root.querySelector(".ch-meta");
  const setTitle = () => { titleEl.textContent = ctx.store.get().conversationTitle || "New conversation"; };
  const setMeta = () => {
    metaEl.textContent = session.recalls || session.writes
      ? `${session.recalls} RECALL${session.recalls === 1 ? "" : "S"} · ${session.writes} WRITE${session.writes === 1 ? "" : "S"}`
      : "";
  };
  setTitle();
  setMeta();
  // the header always shows the current conversation's title, whatever
  // changed it (a reply, a new chat, picking one from the history)
  let shownTitle = ctx.store.get().conversationTitle;
  const unsubTitle = ctx.store.subscribe((st) => {
    if (st.conversationTitle !== shownTitle) { shownTitle = st.conversationTitle; setTitle(); }
  });
  root._cleanup = () => {
    persona?.destroy(); persona = null;
    unsubTitle();
    if (ctx.onStale === onStale) ctx.onStale = null;
    ctx.onChatPicked = null;
    if (ctx.onTurnError === onTurnError) ctx.onTurnError = null;
  };

  const thread = root.querySelector("#thread");

  ctx.openInspector = async (etype, id) => {
    const slot = root.querySelector("#inspector");
    try {
      if (etype && typeof etype === "object") {
        // a file hit from a `files` card — show its text in the same panel
        const f = etype;
        mountInspector(slot, {
          name: f.title || "file", subtitle: "FILE",
          facts: [{ label: "CONTENT", text: (f.text || "").slice(0, 1400) }],
          confidence: 0, sourced_from: 0,
        });
        return;
      }
      mountInspector(slot, await ctx.api.entity(etype, id));
    } catch { /* ignore */ }
  };

  // render whatever transcript we already have (history hydration or prior turns)
  const hydrate = () => {
    thread.innerHTML = "";
    const t = ctx.store.get().transcript;
    if (!t.length) {
      thread.innerHTML = `<div class="thread-empty">Ask about anything you've told IO — people, plans, tasks, places.</div>`;
      return;
    }
    for (const m of t) {
      if (m.role === "user") thread.appendChild(userBubble(m.text));
      else appendIoInstant(thread, m, ctx);
    }
    scroll(thread);
  };
  hydrate();

  // the chat list lives in the global sidebar: picking a chat re-hydrates this thread
  const history = { refresh: () => ctx.refreshChats && ctx.refreshChats() };
  ctx.onChatPicked = () => {
    ctx._cancelReveal && ctx._cancelReveal();
    ctx._composer && ctx._composer.setBusy(false);
    setPersona("standby");
    hydrate(); setTitle(); setMeta();
  };
  // a reply for a chat the user has left: it's saved there; just refresh
  const onStale = () => {
    history.refresh();
    if (!ctx.turns || !ctx.turns.pendingHere()) {
      clearProgress(thread);
      ctx._composer && ctx._composer.setBusy(false);
      setPersona("standby");
    }
  };
  ctx.onStale = onStale;

  ctx.onTurn = (frame) => renderAssistant(thread, frame, ctx, () => { setMeta(); history.refresh(); setTitle(); });
  // the shell's one error path (app.js handleError) lands here while the chat is mounted
  const onTurnError = (frame) => renderAssistant(thread, { ...frame, type: "error" }, ctx, () => { history.refresh(); setTitle(); });
  ctx.onTurnError = onTurnError;
  ctx.onProgress = (f) => {
    addProgress(thread, f.stage, f.detail);
    setPersona(personaMode(f.stage));
    ctx._composer && ctx._composer.setStatus(f.stage);
  };
  ctx.onAsk = (t) => sendTurn(ctx, t);

  const composer = Composer(root.querySelector(".convo-composer"), {
    compact: true,
    ctx,
    placeholder: "Reply, or keep talking",
    onSend: (text) => sendTurn(ctx, text),
    onMic: () => ctx.store.get().voiceOk && ctx.goto("talk"),
    onStop: () => stopTurn(ctx),
  });
  composer.focus();
  ctx._composer = composer;

  // text a view wants in the box for the user to finish (library "ask IO to edit this")
  if (ctx._prefill) { const t = ctx._prefill; ctx._prefill = null; composer.setText(t); }

  // a turn queued from another view (standby ask bar, library "ask about this")
  if (ctx._pending) {
    const t = ctx._pending; ctx._pending = null;
    requestAnimationFrame(() => sendTurn(ctx, t));
  }
}

// Stop: silence any speech and tell the service to cancel the running turn.
// Its "Stopped…" answer arrives like any reply and clears the busy state.
export function stopTurn(ctx) {
  if (ctx.stopAudio) ctx.stopAudio();
  return ctx.api.stop().catch(() => {});
}

export function sendTurn(ctx, text, { confirmToken } = {}) {
  const thread = document.getElementById("thread");
  if (thread) { thread.appendChild(userBubble(text)); scroll(thread); }
  ctx.store.update((s) => ({
    transcript: [...s.transcript, { role: "user", text }],
    // a brand-new chat is titled by its first message (the service's rule)
    conversationTitle: s.conversationTitle || provisionalTitle(text),
  }));

  const frame = { text, source: "text", conversation_id: ctx.store.get().conversationId };
  if (confirmToken) frame.confirm_token = confirmToken;

  const viaWs = ctx.ws && ctx.ws.send(frame);
  const turn = ctx.turns ? ctx.turns.sent(frame.conversation_id) : null;
  setPersona("thinking");
  if (thread) startProgress(thread, viaWs);
  if (ctx._composer) {
    ctx._composer.setBusy(true);
    ctx._composer.setStatus(viaWs ? "Working on it…" : "Thinking…");
  }
  if (!viaWs) {
    ctx.api.sendText({ text, conversationId: frame.conversation_id, confirmToken })
      .then((r) => (ctx.handleTurn || ctx.onTurn)({ ...r, type: "answer" }, turn))
      .catch(() => {
        const err = { type: "error", message: null };
        if (ctx.handleError) ctx.handleError(err, turn);
        else ctx.onTurnError && ctx.onTurnError(err);
      });
  }
}

// ── live "processing" strip while a turn is in flight ────────────────────
function startProgress(thread, live) {
  clearProgress(thread);
  const box = document.createElement("div");
  box.className = "turn-pending";
  box.dataset.t0 = String(Date.now());
  box.innerHTML = `
    <button class="tp-head" type="button" aria-expanded="false">
      <span class="tp-glyph"></span>
      <span class="tp-stage shimmer">${live ? "Working on it…" : "Thinking…"}</span>
      <span class="tp-elapsed lbl"></span>
      <span class="tp-chev">${icon("caretRight", { size: 12 })}</span>
    </button>
    <div class="tp-log" hidden></div>`;
  box.querySelector(".tp-head").addEventListener("click", (e) => {
    const open = box.querySelector(".tp-log").hidden;
    box.querySelector(".tp-log").hidden = !open;
    e.currentTarget.setAttribute("aria-expanded", String(open));
    box.classList.toggle("open", open);
  });
  thread.appendChild(box);
  box._timer = setInterval(() => {
    const s = ((Date.now() - +box.dataset.t0) / 1000).toFixed(1);
    const el = box.querySelector(".tp-elapsed");
    if (el) el.textContent = s + "s";
  }, 100);
  scroll(thread);
}

function addProgress(thread, stage, detail) {
  let box = thread.querySelector(".turn-pending");
  if (!box) { startProgress(thread, true); box = thread.querySelector(".turn-pending"); }
  const st = box.querySelector(".tp-stage");
  if (st && st.textContent !== stage) {
    st.textContent = stage;
    st.classList.remove("swap"); void st.offsetWidth; st.classList.add("swap");
  }
  const line = document.createElement("div");
  line.className = "tp-line";
  line.innerHTML = `<span>${escHtml(stage)}</span>${detail ? `<span class="tp-detail">${escHtml(detail)}</span>` : ""}`;
  box.querySelector(".tp-log").appendChild(line);
  scroll(thread);
}

function clearProgress(thread) {
  const box = thread && thread.querySelector(".turn-pending");
  if (box) { clearInterval(box._timer); box.remove(); }
}

// hand the finished log to the answer bubble as a collapsed <details>
function takeProgressSteps(thread) {
  const box = thread && thread.querySelector(".turn-pending");
  if (!box) return null;
  clearInterval(box._timer);
  const lines = [...box.querySelectorAll(".tp-line")].map((l) => l.innerHTML);
  const secs = (Date.now() - +box.dataset.t0) / 1000;
  const open = box.classList.contains("open");
  box.remove();
  if (!lines.length) return null;
  return { lines, secs, open };
}

function escHtml(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function renderAssistant(thread, frame, ctx, after) {
  if (frame.type === "error") {
    setPersona("standby");
    clearProgress(thread);
    ctx._composer && ctx._composer.setBusy(false);
    renderError(thread, frame.message);
    after && after();          // the user's message is saved: show the chat in the rail
    return;
  }
  ctx.store.set({
    conversationId: frame.conversation_id,
    // the header shows THIS conversation's title (its first message)
    conversationTitle: titleAfter(ctx.store.get(), frame),
  });
  // a recall is a turn that used memory (a sources card), not every query-routed turn
  if ((frame.cards || []).some((c) => c.type === "sources" && c.count > 0)) session.recalls++;
  if (frame.kind === "ack") session.writes++;

  const steps = takeProgressSteps(thread);
  ctx._composer && ctx._composer.setBusy(false);

  const b = ioBubble();
  b.setStreaming(true);
  thread.appendChild(b.el);
  if (steps) {
    const d = document.createElement("details");
    d.className = "turn-steps";
    d.open = steps.open;
    d.innerHTML =
      `<summary>${thoughtLabel(steps.secs)}<span class="tp-chev">${icon("caretRight", { size: 12 })}</span></summary>` +
      `<div class="ts-log">${steps.lines.map((l) => `<div class="tp-line">${l}</div>`).join("")}</div>`;
    b.actions.appendChild(d);
  }
  scroll(thread);

  const opts = {
    cps: ctx.store.get().typingCps,
    minThinkMs: ctx.store.get().minThinkMs,
    onProgress: () => scroll(thread),
    onDone: () => {
      setPersona("standby");
      b.body.innerHTML = renderMarkdown(frame.text);
      b.setStreaming(false);
      renderCards(b, frame, ctx);
      openInspectorFor(frame, ctx);
      scroll(thread);
      after && after();
    },
  };
  setPersona("speaking");
  const cancel = revealText(b.body, frame.text, opts);
  ctx._cancelReveal = cancel;
  ctx.store.update((s) => ({
    transcript: [...s.transcript, { role: "io", text: frame.text, shape: frame.shape, cards: frame.cards }],
  }));

  if (frame.pending_token) {
    const bar = document.createElement("div");
    bar.className = "gate-actions";
    const dismiss = () => { bar.remove(); ctx._composer && ctx._composer.focus(); };
    // A "Did you finish X?" gate: "no" must reach the server, which then
    // files what the user said as a note — dismissing would leave it unfiled.
    const confirmDone = frame.gate_kind === "confirm_done";
    const sayNo = () => { bar.remove(); sendTurn(ctx, "no", { confirmToken: frame.pending_token }); };
    // gate-choice: a completion "which one do you mean?" gate lists numbered
    // candidates in frame.text ("1. call the dentist\n2. book the follow-up").
    // Two or more numbered lines → one button per candidate that answers with
    // its number; anything else is a plain store-confirmation Yes / Rephrase bar.
    const choices = [];
    const choiceRe = /^\s*(\d+)\.\s+(.+?)\s*$/gm;
    let m;
    while ((m = choiceRe.exec(frame.text))) choices.push({ n: m[1], title: m[2] });
    if (frame.intent === "mail") {
      // a send / archive / mark-read proposal: nothing happens without Allow
      bar.innerHTML = `<button class="btn btn-primary" data-yes>Allow</button><button class="btn" data-deny>Don't allow</button>`;
      bar.querySelector("[data-yes]").onclick = () => { bar.remove(); sendTurn(ctx, "yes", { confirmToken: frame.pending_token }); };
      bar.querySelector("[data-deny]").onclick = () => { bar.remove(); sendTurn(ctx, "no", { confirmToken: frame.pending_token }); };
    } else if (choices.length >= 2) {
      bar.innerHTML =
        choices
          .map((c) => `<button class="btn gate-choice" data-n="${esc(c.n)}">${esc(c.title)}</button>`)
          .join("") +
        `<button class="btn" data-no>${confirmDone ? "No, save it" : "Never mind"}</button>`;
      bar.querySelectorAll("[data-n]").forEach((btn) => {
        btn.onclick = () => {
          bar.remove();
          sendTurn(ctx, String(btn.dataset.n), { confirmToken: frame.pending_token });
        };
      });
      bar.querySelector("[data-no]").onclick = confirmDone ? sayNo : dismiss;
    } else if (frame.intent === "coding" && frame.gate_kind === "merge") {
      // a local merge of the handoff branch; never pushed
      bar.innerHTML = `<button class="btn btn-primary" data-yes>Merge</button><button class="btn" data-deny>Don't merge</button>`;
      bar.querySelector("[data-yes]").onclick = () => { bar.remove(); sendTurn(ctx, "yes", { confirmToken: frame.pending_token }); };
      bar.querySelector("[data-deny]").onclick = () => { bar.remove(); sendTurn(ctx, "no", { confirmToken: frame.pending_token }); };
    } else if (frame.intent === "agent" && frame.gate_kind === "access") {
      // a folder outside IO's locations: one click, for this task or for good
      bar.innerHTML = `<button class="btn btn-primary" data-yes>Allow for this task</button><button class="btn" data-always>Always allow</button><button class="btn" data-deny>Don't allow</button>`;
      bar.querySelector("[data-yes]").onclick = () => { bar.remove(); sendTurn(ctx, "yes", { confirmToken: frame.pending_token }); };
      bar.querySelector("[data-always]").onclick = () => { bar.remove(); sendTurn(ctx, "always", { confirmToken: frame.pending_token }); };
      bar.querySelector("[data-deny]").onclick = () => { bar.remove(); sendTurn(ctx, "no", { confirmToken: frame.pending_token }); };
    } else if (frame.intent === "agent") {
      // the agent paused for a per-folder grant: answer it either way
      bar.innerHTML = `<button class="btn btn-primary" data-yes>Allow</button><button class="btn" data-deny>Don't allow</button>`;
      bar.querySelector("[data-yes]").onclick = () => { bar.remove(); sendTurn(ctx, "yes", { confirmToken: frame.pending_token }); };
      bar.querySelector("[data-deny]").onclick = () => { bar.remove(); sendTurn(ctx, "no", { confirmToken: frame.pending_token }); };
    } else {
      bar.innerHTML = confirmDone
        ? `<button class="btn btn-primary" data-yes>Yes, done</button><button class="btn" data-no>No, save it</button>`
        : `<button class="btn btn-primary" data-yes>Yes</button><button class="btn" data-no>Rephrase</button>`;
      bar.querySelector("[data-yes]").onclick = () => { bar.remove(); sendTurn(ctx, "yes", { confirmToken: frame.pending_token }); };
      bar.querySelector("[data-no]").onclick = confirmDone ? sayNo : dismiss;
    }
    b.actions.appendChild(bar);
  }
}

function renderCards(b, frame, ctx) {
  const cards = frame.cards || [];
  for (const c of cards) {
    if (c.type === "record") b.cards.appendChild(recordPills(c, ctx));
    else if (c.type === "gallery") { /* handled by the shell → library view */ }
    else b.cards.appendChild(renderCard(c, ctx));
  }
  b.cards.classList.toggle("has", b.cards.childElementCount > 0);
}

// mockup 3b renders a record as a row of small pills under the answer, not a card
function recordPills(card, ctx) {
  const wrap = document.createElement("div");
  wrap.className = "chips io-record-pills";
  const meta = [card.kind, card.domain].filter(Boolean).join(" · ");
  wrap.innerHTML =
    (meta ? `<span class="chip">${esc(meta)}</span>` : "") +
    (card.entities || []).map((e) =>
      `<button class="chip${e.etype === "person" ? " person" : ""}" data-etype="${e.etype}" data-id="${e.id}">${esc(e.name)}</button>`).join("");
  wrap.addEventListener("click", (ev) => {
    const btn = ev.target.closest(".chip[data-etype]");
    if (btn && ctx.openInspector) ctx.openInspector(btn.dataset.etype, +btn.dataset.id);
  });
  return wrap;
}

function openInspectorFor(frame, ctx) {
  const rec = (frame.cards || []).find((c) => c.type === "record" && (c.entities || []).length);
  if (rec) ctx.openInspector(rec.entities[0].etype, rec.entities[0].id);
}

function appendIoInstant(thread, m, ctx) {
  const b = ioBubble();
  b.body.innerHTML = renderMarkdown(m.text);
  thread.appendChild(b.el);
  renderCards(b, { cards: m.cards }, ctx);
}

function renderError(thread, msg) {
  if (!thread) return;
  const d = document.createElement("div");
  d.className = "msg io error";
  d.setAttribute("role", "status");
  d.innerHTML = `<span class="err-dot" aria-hidden="true"></span><span></span>`;
  d.lastElementChild.textContent = errorLine(msg);
  thread.appendChild(d);
  scroll(thread);
}

export function appendUserLine(ctx, text) {
  const thread = document.getElementById("thread");
  if (thread) { thread.appendChild(userBubble(text)); scroll(thread); }
  ctx.store.update((s) => ({ transcript: [...s.transcript, { role: "user", text }] }));
}

function scroll(thread) {
  const empty = thread.querySelector(".thread-empty");
  if (empty) empty.remove();
  thread.scrollTop = thread.scrollHeight;
}
