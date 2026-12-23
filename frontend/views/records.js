// Memory browser — every record IO has stored, editable and deletable.
// The place to clean up bad / misunderstood extractions.
import { icon } from "../vendor/icons.js";

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
const KIND_GLYPH = {
  event: "clockCounterClockwise", task: "listChecks", chore: "listChecks",
  note: "fileText", fact: "fileText", habit: "clockCounterClockwise",
};
const whenText = (iso, ends, precision) => {
  if (!iso) return "";
  const d = new Date(iso);
  if (precision === "month") return d.toLocaleDateString([], { month: "long", year: "numeric" });
  if (precision === "year") return String(d.getFullYear());
  const day = (x) => x.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
  return ends ? `${day(d)} – ${day(new Date(ends))}` : day(d);
};

export function mount(root, ctx) {

  root.innerHTML = `
    <section class="records">
      <div class="records-head">
        <button class="records-back" aria-label="Back to chat">${icon("chatDots", { size: 18 })}</button>
        <h1>Memory</h1>
        <span class="records-count lbl"></span>
        <button class="records-galaxy" title="See it as a galaxy">${icon("planet", { size: 15 })}<span>Galaxy</span></button>
        <div class="records-filters"></div>
        <div class="records-collections"></div>
      </div>
      <div class="records-list"></div>
    </section>`;

  root.querySelector(".records-back").onclick = () => ctx.goto("conversation");
  root.querySelector(".records-galaxy").onclick = () => ctx.goto("galaxy");
  const listEl = root.querySelector(".records-list");
  const filtersEl = root.querySelector(".records-filters");
  const collectionsEl = root.querySelector(".records-collections");
  const countEl = root.querySelector(".records-count");

  let all = [];
  let domain = null;
  let kind = null;
  let collections = [];

  function render() {
    const rows = all.filter((r) =>
      (!domain || (r.domain || "—") === domain) && (!kind || r.kind === kind));
    countEl.textContent = `${rows.length} of ${all.length}`;

    const domains = [...new Set(all.map((r) => r.domain || "—"))].sort();
    filtersEl.innerHTML =
      `<button class="rec-filter${domain === null ? " on" : ""}" data-d="">all</button>` +
      domains.map((d) => `<button class="rec-filter${domain === d ? " on" : ""}" data-d="${esc(d)}">${esc(d)}</button>`).join("");
    filtersEl.querySelectorAll(".rec-filter").forEach((b) => {
      b.onclick = () => { domain = b.dataset.d || null; render(); };
    });

    collectionsEl.innerHTML = collections.map((c) =>
      `<button class="col-filter${kind === c.kind_slug ? " on" : ""}" data-k="${esc(c.kind_slug)}">${esc(c.name)} <span class="col-filter-count">${c.open_count}/${c.open_count + c.done_count}</span></button>`
    ).join("");
    collectionsEl.querySelectorAll(".col-filter").forEach((b) => {
      b.onclick = () => { kind = kind === b.dataset.k ? null : b.dataset.k; render(); };
    });

    if (!rows.length) {
      listEl.innerHTML = `<div class="records-empty">Nothing stored${domain ? " in this domain" : " yet"}.</div>`;
      return;
    }
    // First screenful now, the rest in idle-time batches: mounting 300 rows in
    // one task stalled the view change by >100 ms.
    listEl.innerHTML = "";
    const mine = ++paintSeq;
    let i = 0;
    const batch = (n) => {
      if (mine !== paintSeq) return;
      const frag = document.createDocumentFragment();
      for (const end = Math.min(rows.length, i + n); i < end; i++) frag.appendChild(rowEl(rows[i]));
      listEl.appendChild(frag);
      if (i < rows.length) (window.requestIdleCallback || setTimeout)(() => batch(50), { timeout: 200 });
    };
    batch(24);
  }
  let paintSeq = 0;

  function rowEl(r) {
    const row = document.createElement("div");
    row.className = "record-row";
    row.dataset.id = r.id;
    const glyph = KIND_GLYPH[r.kind] || "circle";
    const checkable = r.status === "open" || r.status === "done";
    row.innerHTML = `
      ${checkable ? `<button class="record-check" aria-pressed="${r.status === "done"}" aria-label="Toggle done">${icon(r.status === "done" ? "checkCircle" : "circle", { size: 15 })}</button>` : ""}
      <span class="record-glyph">${icon(glyph, { size: 15 })}</span>
      <div class="record-main">
        <div class="record-title${r.status === "done" ? " done" : ""}" contenteditable="plaintext-only" spellcheck="false">${esc(r.title)}</div>
        <div class="record-meta">
          <span class="record-tag">${esc([r.kind, r.domain].filter(Boolean).join(" · "))}</span>
          <button class="record-when" title="Edit date">${r.when ? whenText(r.when, r.ends, r.precision) : "+ date"}</button>
          ${(r.entities || []).map((e) =>
            `<button class="record-chip${e.etype === "person" ? " person" : ""}" data-etype="${e.etype}" data-id="${e.id}">${esc(e.name)}</button>`).join("")}
        </div>
      </div>
      <button class="record-del" aria-label="Delete">${icon("trash", { size: 15 })}</button>`;

    const title = row.querySelector(".record-title");
    title.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); title.blur(); } });
    title.addEventListener("blur", async () => {
      const t = title.textContent.trim();
      if (!t || t === r.title) { title.textContent = r.title; return; }
      try { const u = await ctx.api.editRecord(r.id, { title: t }); r.title = u.title; }
      catch { title.textContent = r.title; }
    });

    row.querySelector(".record-when").onclick = async () => {
      const phrase = window.prompt("When? (e.g. 'the 10th of september', 'tomorrow', or blank to clear)", "");
      if (phrase === null) return;
      try {
        const u = await ctx.api.editRecord(r.id, { when_phrase: phrase });
        r.when = u.when; r.ends = u.ends; r.precision = u.precision;
        row.querySelector(".record-when").textContent = r.when ? whenText(r.when, r.ends, r.precision) : "+ date";
      } catch (e) { row.querySelector(".record-when").textContent = "bad date"; setTimeout(render, 900); }
    };

    const chk = row.querySelector(".record-check");
    if (chk) chk.addEventListener("click", async () => {
      const next = chk.getAttribute("aria-pressed") === "true" ? "open" : "done";
      chk.setAttribute("aria-pressed", String(next === "done"));
      chk.innerHTML = icon(next === "done" ? "checkCircle" : "circle", { size: 15 });
      row.querySelector(".record-title").classList.toggle("done", next === "done");
      try { const u = await ctx.api.editRecord(r.id, { status: next }); r.status = u.status; }
      catch {
        chk.setAttribute("aria-pressed", String(next !== "done"));
        chk.innerHTML = icon(next !== "done" ? "checkCircle" : "circle", { size: 15 });
        row.querySelector(".record-title").classList.toggle("done", next !== "done");
      }
    });

    row.querySelectorAll(".record-chip[data-etype]").forEach((c) => {
      c.onclick = () => ctx.openInspector && ctx.openInspector(c.dataset.etype, +c.dataset.id);
    });

    const del = row.querySelector(".record-del");
    del.onclick = () => {
      if (!row.classList.contains("confirm")) {
        row.classList.add("confirm");
        del.innerHTML = "delete?";
        setTimeout(() => { row.classList.remove("confirm"); del.innerHTML = icon("trash", { size: 15 }); }, 3000);
        return;
      }
      ctx.api.deleteRecord(r.id).then(() => {
        all = all.filter((x) => x.id !== r.id);
        row.remove();
        render();
      }).catch(() => { row.classList.remove("confirm"); del.innerHTML = icon("trash", { size: 15 }); });
    };
    return row;
  }

  ctx.api.records().then((d) => { all = d; render(); })
    .catch(() => { listEl.innerHTML = `<div class="records-empty">Couldn't load records.</div>`; });
  ctx.api.collections().then((d) => { collections = d; render(); }).catch(() => {});
}
