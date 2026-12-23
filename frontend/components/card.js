import { icon } from "../vendor/icons.js";

const KIND_GLYPH = { event: "◆", task: "○", chore: "↻", note: "·" };

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date();
  const same = d.toDateString() === today.toDateString();
  return same
    ? "today · " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString([], { month: "short", day: "numeric" });
}

function wireChecks(root, ctx) {
  root.querySelectorAll(".task-check").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const row = btn.closest(".task-row");
      const id = +row.dataset.id;
      const next = btn.getAttribute("aria-pressed") === "true" ? "open" : "done";
      row.querySelector(".task-t").classList.toggle("done", next === "done");
      btn.setAttribute("aria-pressed", String(next === "done"));
      btn.innerHTML = icon(next === "done" ? "checkCircle" : "circle", { size: 14, cls: "task-i" });
      try { await ctx.api.editRecord(id, { status: next }); }
      catch {
        btn.setAttribute("aria-pressed", String(next !== "done"));
        btn.innerHTML = icon(next !== "done" ? "checkCircle" : "circle", { size: 14, cls: "task-i" });
        row.querySelector(".task-t").classList.toggle("done", next !== "done");
      }
    });
  });
}

// "Connect Gmail" / "Reconnect Drive files": shown under a reply that says the
// feature is unavailable. Connects in place (browser sign-in), or, when there is
// no Google OAuth client yet, opens the Settings place with the setup steps.
function connectCard(card, ctx, el) {
  const feat = card.feature;
  const ic = feat === "gmail" ? "envelope" : "folder";
  const lead = card.state === "reconnect" ? "warning" : ic;
  el.innerHTML = `
    <span class="cn-ico">${icon(lead, { size: 18 })}</span>
    <span class="cn-t"><b>${escape(card.label)}</b><span class="cn-note"></span></span>
    <button type="button" class="btn cn-go">${icon(card.act === "settings" ? "gear" : "arrowSquareOut", { size: 14 })}
      <span>${card.act === "settings" ? "Open setup" : escape(card.state === "reconnect" ? "Reconnect" : "Connect")}</span></button>`;
  const note = el.querySelector(".cn-note"), go = el.querySelector(".cn-go");
  go.onclick = async () => {
    if (card.act === "settings") { ctx.openSettings(feat); return; }
    go.disabled = true;
    note.textContent = "Finish signing in in your browser…";
    try {
      await (feat === "gmail" ? ctx.api.gmailConnect() : ctx.api.driveConnect());
      for (let i = 0; i < 120; i++) {
        await new Promise((r) => setTimeout(r, 1500));
        if (!el.isConnected) return;
        const s = await (feat === "gmail" ? ctx.api.gmail() : ctx.api.drive());
        if (s.connecting) continue;
        if (s.error) { note.textContent = s.error; go.disabled = false; return; }
        if (s.state ? s.state === "connected" : s.connected && !s.needs_reconsent) {
          note.textContent = "Connected. Ask me again.";
          el.querySelector(".cn-ico").innerHTML = icon("checkCircle", { size: 18 });
          go.hidden = true;
        } else { note.textContent = "Not connected yet."; go.disabled = false; }
        return;
      }
    } catch { note.textContent = "Couldn't reach IO."; go.disabled = false; }
  };
}

export function renderCard(card, ctx) {
  const el = document.createElement("div");
  el.className = "card card-" + card.type;
  el.dataset.type = card.type;

  if (card.type === "galaxy_theme") {
    const t = card.theme || {}, pal = t.palette || {};
    el.innerHTML = `
      <span class="gt-swatch" style="--a:${escape(pal.primary)};--b:${escape(pal.secondary)};--c:${escape(pal.accent)}"></span>
      <span class="gt-t"><b>${escape(card.label)}</b><span>${escape(t.surface || "")}${t.rings && t.rings.enabled ? " · ringed" : ""}</span></span>
      <button class="btn gt-open">Open galaxy</button>`;
    el.querySelector(".gt-open").onclick = () => {
      if (!ctx) return;
      ctx.store.set({ galaxyFocus: card.planet });
      ctx.goto("galaxy");
    };
    return el;
  }
  if (card.type === "connect") { connectCard(card, ctx, el); return el; }
  if (card.type === "coding") return codingCard(card, ctx, el);
  if (card.type === "record") {
    const meta = [card.kind, card.domain].filter(Boolean).join(" · ").toUpperCase();
    const start = when(card.when || card.due);
    const w = start && card.ends ? `${start} – ${when(card.ends)}` : start;
    el.innerHTML = `
      <div class="card-h lbl">
        <span class="card-glyph">${KIND_GLYPH[card.kind] || "·"}</span>
        <span>${meta}</span>${w ? `<span class="sep">—</span><span class="card-when">${w}</span>` : ""}
      </div>
      <div class="card-title">${escape(card.title)}</div>
      <div class="chips">${(card.entities || []).map((e) =>
        `<button class="chip${e.etype === "person" ? " person" : ""}" data-etype="${e.etype}" data-id="${e.id}">${escape(e.name)}</button>`).join("")}</div>`;
    if (ctx) {
      el.querySelector(".chips").addEventListener("click", (ev) => {
        const b = ev.target.closest(".chip");
        if (b) ctx.openInspector && ctx.openInspector(b.dataset.etype, +b.dataset.id);
      });
    }
  } else if (card.type === "tasklist") {
    el.innerHTML = `<div class="tasklist">${card.items.map((it) => `
      <div class="task-row" data-id="${it.record_id}">
        <button class="task-check" aria-pressed="${it.status === "done"}" aria-label="Toggle done">
          ${icon(it.status === "done" ? "checkCircle" : "circle", { size: 14, cls: "task-i" })}
        </button>
        <span class="task-t${it.status === "done" ? " done" : ""}">${escape(it.title)}</span>
        <span class="lbl task-due">${it.due ? when(it.due).toUpperCase() : (it.status || "").toUpperCase()}</span>
      </div>`).join("")}${card.more ? `<div class="lbl task-more">+${card.more} MORE</div>` : ""}</div>`;
    if (ctx) {
      wireChecks(el, ctx);
    }
  } else if (card.type === "collection") {
    el.className = "card card-collection";
    el.innerHTML = `
      <div class="cc-head">${escape(card.name)}<span class="lbl">${card.items.length + (card.more || 0)}</span></div>
      <div class="cc-list">${card.items.map((it) => `
        <div class="task-row" data-id="${it.record_id}">
          ${card.checkable ? `<button class="task-check" aria-pressed="${it.status === "done"}" aria-label="Toggle">${icon(it.status === "done" ? "checkCircle" : "circle", { size: 14 })}</button>` : `<span class="cc-dot"></span>`}
          <span class="task-t${it.status === "done" ? " done" : ""}">${escape(it.title)}</span>
        </div>`).join("")}${card.more ? `<div class="lbl task-more">+${card.more} MORE</div>` : ""}</div>
      <form class="cc-add"><input type="text" placeholder="Add ${escape(card.item_noun || "item")}" /></form>`;
    if (ctx) {
      wireChecks(el, ctx);
      el.querySelector(".cc-add").addEventListener("submit", (e) => {
        e.preventDefault();
        const v = e.target.querySelector("input").value.trim();
        if (v && ctx.onAsk) { ctx.onAsk(`add ${v} to my ${card.name}`); e.target.reset(); }
      });
    }
  } else if (card.type === "sources") {
    el.className = "card-sources lbl";
    el.innerHTML = `${icon("brain", { size: 13 })}<span>${card.count} ${card.count === 1 ? "MEMORY" : "MEMORIES"} USED</span>` +
      (card.labels || []).map((l) => `<span class="sep">·</span><span>${escape(l).toUpperCase()}</span>`).join("");
  } else if (card.type === "web") {
    el.className = "card card-web lbl";
    const tier = card.cached ? "CACHED" : (card.tier === "a" ? "INSTANT" : "WEB");
    el.innerHTML =
      `${icon("globe", { size: 13 })}<span>${tier} · ${escape(card.kind || "").toUpperCase()}</span>` +
      (card.sources || []).map((s) => {
        let host = s.url;
        try { host = new URL(s.url).hostname.replace(/^www\./, ""); } catch { /* keep */ }
        return `<a class="web-src" href="${escape(s.url)}" target="_blank" rel="noopener" title="${escape(s.title)}">${escape(host)}</a>`;
      }).join("");
  } else if (card.type === "mail_files") {
    mailFilesCard(card, ctx, el);
  } else if (card.type === "files") {
    el.className = "card card-files";
    const hits = uniqueHits(card.hits || []);
    const n = Math.max(card.searched || 0, hits.length);
    el.innerHTML = `<div class="card-h lbl"><span>${n} ${n === 1 ? "FILE" : "FILES"} SEARCHED</span></div>`;
    for (const h of hits) {
      const name = fileName(h.path);
      const row = document.createElement("button");
      row.className = "file-row";
      row.title = h.path;                         // the full path, on hover
      const md = /\.(md|markdown)$/i.test(name);
      row.innerHTML =
        `${icon(h.media_kind ? "file" : md ? "fileMd" : "fileText", { size: 15, cls: "file-i" })}` +
        `<span class="file-name">${escape(name)}</span>` +
        (h.why ? `<span class="file-why">${escape(h.why)}</span>` : "");
      row.addEventListener("click", async () => {
        if (!ctx || !ctx.api) return;
        try {
          const doc = await ctx.api.fileContent(h.path);
          if (ctx.openInspector) {
            ctx.openInspector({ kind: "file", title: doc.title || fileName(h.path), path: h.path, text: doc.text });
          } else {
            const pre = document.createElement("pre");
            pre.className = "file-dump";
            pre.textContent = doc.text;
            el.appendChild(pre);
          }
        } catch { /* ignore */ }
      });
      el.appendChild(row);
    }
  }
  return el;
}

// Attachment chips: name, size, an icon by type, and (for mail still in Gmail) a
// download button. `saved` rows show where the file went; `outgoing` rows are the
// files on a send gate. Risky types carry a warning. Nothing here opens a file.
export function fileSize(n) {
  if (!n) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1073741824) return `${(n / 1048576).toFixed(1)} MB`;
  return `${(n / 1073741824).toFixed(1)} GB`;
}
export function mailFileIcon(name, mime) {
  const n = String(name || "").toLowerCase();
  if (/^image\//.test(mime || "") || /\.(png|jpe?g|gif|webp|heic|bmp)$/.test(n)) return "image";
  if (/\.(txt|md|csv|json|log|rtf)$/.test(n)) return "fileText";
  return "file";
}
function mailFilesCard(card, ctx, el) {
  el.className = "card card-files card-mailfiles";
  const items = card.items || [];
  const n = items.length;
  const head = card.mode === "saved" ? "SAVED" : card.mode === "outgoing" ? "ATTACHED" : "ATTACHMENTS";
  el.innerHTML = `<div class="card-h lbl"><span>${n} ${head}</span>` +
    (card.folder ? `<span class="mf-where">${escape(card.folder)}</span>` : "") + `</div>`;
  for (const it of items) {
    const row = document.createElement("div");
    row.className = "mf-row" + (it.risky ? " risky" : "");
    const status = it.saved_path ? "saved" : it.note ? "note" : "";
    row.innerHTML =
      `${icon(mailFileIcon(it.name, it.mime), { size: 15, cls: "file-i" })}` +
      `<span class="file-name" title="${escape(it.saved_path || it.name)}">${escape(it.name)}</span>` +
      `<span class="mf-size">${escape(fileSize(it.size))}</span>` +
      (it.risky ? `<span class="mf-warn" title="${escape(it.risky)}">${icon("warning", { size: 14 })}</span>` : "") +
      (it.note && !it.saved_path ? `<span class="mf-note">${escape(it.note)}</span>` : "") +
      (it.saved_path ? `<span class="mf-done">${icon("check", { size: 13 })}</span>` : "");
    if (card.mode === "available" && it.message_id && ctx && ctx.api) {
      const btn = document.createElement("button");
      btn.className = "mf-dl";
      btn.title = `Download ${it.name}`;
      btn.setAttribute("aria-label", `Download ${it.name}`);
      btn.innerHTML = icon("download", { size: 15 });
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          const r = await ctx.api.mailAttachmentDownload(it);
          btn.innerHTML = icon("check", { size: 15 });
          btn.title = `Saved to ${r.path}`;
          row.classList.add("saved");
          if (r.risky) row.title = r.risky;
        } catch (e) {
          btn.disabled = false;
          btn.innerHTML = icon("download", { size: 15 });
          btn.title = String(e.message || e);
          row.classList.add("failed");
        }
      });
      row.appendChild(btn);
    }
    el.appendChild(row);
  }
}

// A Claude Code handoff: polls the service while the job runs.
function codingCard(card, ctx, el) {
  el.classList.add("card-coding");
  el.innerHTML = `
    <div class="cd-h"><b>${escape(card.project)}</b><span class="cd-branch">${escape(card.branch)}</span><span class="cd-st"></span></div>
    <div class="cd-step"></div>
    <div class="cd-files"></div>
    <pre class="cd-diff" hidden></pre>
    <div class="cd-sum"></div>
    <div class="cd-act"><button class="btn cd-cancel">Cancel</button></div>`;
  const q = (c) => el.querySelector(c);
  const fmt = (s) => (s >= 60 ? `${Math.floor(s / 60)}m ${String(Math.floor(s % 60)).padStart(2, "0")}s` : `${Math.floor(s)}s`);
  let timer = null;
  const paint = (s) => {
    const live = s.status === "running";
    q(".cd-st").textContent = live ? `working · ${fmt(s.elapsed_s)}` : `${s.status} · ${fmt(s.elapsed_s)}`;
    q(".cd-step").textContent = live ? s.step : "";
    q(".cd-step").hidden = !live;
    q(".cd-files").textContent = s.files_touched.length ? "Changed: " + s.files_touched.join(", ") : "";
    q(".cd-cancel").hidden = !live;
    if (!live) {
      q(".cd-sum").textContent = s.summary || "";
      if (s.diff && s.diff.text) { q(".cd-diff").textContent = s.diff.text; q(".cd-diff").hidden = false; }
      if (timer) { clearInterval(timer); timer = null; }
    }
  };
  const tick = async () => {
    if (!el.isConnected && timer) { clearInterval(timer); timer = null; return; }
    try { paint(await ctx.api.codingJob(card.job_id)); }
    catch { q(".cd-st").textContent = "no longer tracked"; if (timer) { clearInterval(timer); timer = null; } }
  };
  q(".cd-cancel").onclick = async () => { try { await ctx.api.codingCancel(card.job_id); tick(); } catch { /* ignore */ } };
  if (ctx && ctx.api) { tick(); timer = setInterval(tick, 2000); }
  else q(".cd-act").hidden = true;
  return el;
}

export const fileName = (p) => String(p || "").split(/[\\/]/).filter(Boolean).pop() || String(p || "");

// one row per file, whatever the service sent
export function uniqueHits(hits) {
  const seen = new Set();
  return hits.filter((h) => !seen.has(h.path) && seen.add(h.path));
}

function escape(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
