// Account → Import: bring in what ChatGPT, Claude and Gemini know about you
// from their official data exports. Local only: the file goes to IO's own
// service, which parses it, extracts in the background and stages the result
// for review here. Wording lives in ../imports.js.
import {
  commitBody, jobMessage, looksLikeExport, previewSummary, serviceName,
} from "../imports.js";

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const GROUPS = [
  ["people", "People"], ["places", "Places"], ["items", "Things"],
  ["occasions", "Dates"], ["facts", "Facts"],
];

export function mountImport(box, ctx, { file = null } = {}) {
  let help = null;
  let prompt = "";
  let job = null;          // the job this panel follows
  let pv = null;           // its preview
  let ticked = {};
  let sensitive = false;
  let note = "";
  let timer = null;
  let armedUndo = false;

  const alive = () => box.isConnected;

  async function refresh() {
    clearTimeout(timer);
    try {
      const { jobs } = await ctx.api.imports();
      job = jobs[0] || null;
    } catch { job = null; }
    if (job && job.status === "ready" && !pv) {
      try { pv = await ctx.api.importPreview(job.id); } catch { pv = null; }
    }
    paint();
    if (job && (job.status === "running") && alive()) timer = setTimeout(refresh, 1500);
  }

  async function upload(f) {
    if (!looksLikeExport(f.name)) {
      note = `${f.name} isn't an export file. Use the .zip you downloaded, or the conversations.json / MyActivity file inside it.`;
      paint();
      return;
    }
    note = `Reading ${f.name}…`;
    pv = null; ticked = {}; sensitive = false;
    paint();
    try {
      job = await ctx.api.importUpload(f);
      note = "";
    } catch (err) {
      note = err.detail || String(err.message || err);
    }
    refresh();
  }

  function helpHtml() {
    if (!help) return "";
    return help.map((s) => `
      <details class="imp-help">
        <summary>How to get your ${esc(s.name)} export</summary>
        <ol>${s.steps.map((t) => `<li>${esc(t)}</li>`).join("")}</ol>
        <p class="settings-note">File: ${esc(s.file)}</p>
      </details>`).join("");
  }

  function previewHtml() {
    if (!pv) return "";
    const g = pv.groups;
    const on = (it) => (it.key in ticked ? ticked[it.key] : it.checked);
    const row = (it, kind) => {
      const disabled = kind === "facts" && it.sensitive && !sensitive;
      const label = kind === "facts" ? it.title : it.name;
      let meta = "";
      if (kind === "facts") {
        meta = it.reason ? `<em>${esc(it.reason)}</em>` : "";
      } else if (it.status === "match") {
        meta = `<em>already known${it.match && it.match !== it.name ? `: ${esc(it.match)}` : ""}</em>`;
      } else if (it.status === "maybe") {
        meta = `<em>maybe ${esc(it.match)}</em>`;
      } else if (kind === "occasions" && it.date) {
        meta = `<em>${esc(it.date)}</em>`;
      }
      const src = kind === "facts" && it.source ? ` title="${esc(it.source)}"` : "";
      return `<label class="imp-item${disabled ? " off" : ""}"${src}>
        <input type="checkbox" data-key="${esc(it.key)}" ${on(it) && !disabled ? "checked" : ""} ${disabled ? "disabled" : ""}/>
        <span>${esc(label)}</span>${meta}</label>`;
    };
    const lists = GROUPS.filter(([k]) => (g[k] || []).length).map(([k, title]) => `
      <details class="imp-group" ${k === "facts" || k === "people" ? "open" : ""}>
        <summary>${title} <span>${g[k].length}</span></summary>
        <div class="imp-list">${g[k].map((it) => row(it, k)).join("")}</div>
      </details>`).join("");
    const nSens = pv.summary.sensitive || 0;
    return `
      <div class="imp-preview">
        <p class="imp-sum">${esc(previewSummary(pv.summary))}</p>
        ${nSens ? `<label class="cfg-row imp-sens">
          <span class="cfg-l">Include health and money facts<small>${nSens} left out by default</small></span>
          <input type="checkbox" class="cfg-switch" data-sens ${sensitive ? "checked" : ""}/></label>` : ""}
        ${lists || '<p class="settings-note">Nothing personal turned up in this export.</p>'}
      </div>`;
  }

  const busy = () => job && (job.status === "running" || job.status === "paused");

  function shell() {
    box.innerHTML = `
      <p class="settings-note">Bring in what ChatGPT, Claude or Gemini know about you from their data
        export. The file is read on this computer and nothing is sent anywhere. You review everything before it's saved.</p>
      <div class="imp-helps"></div>
      <label class="imp-drop" tabindex="0">
        <input type="file" accept=".zip,.json,.html,.htm" hidden/>
        <strong>Drop your export here</strong>
        <span>or click to choose the .zip</span>
      </label>
      <details class="imp-help imp-paste">
        <summary>Or paste what an AI already knows about you</summary>
        <ol>
          <li>Copy this prompt and send it to Claude (or ChatGPT / Gemini) with memory turned on.</li>
          <li>Copy its whole answer and paste it below.</li>
        </ol>
        <pre class="imp-prompt"></pre>
        <div class="upd-actions"><button type="button" class="upd-btn" data-copy>Copy prompt</button></div>
        <textarea class="imp-text" rows="6" spellcheck="false" placeholder="Paste the answer here"></textarea>
        <div class="upd-actions"><button type="button" class="upd-btn primary" data-read>Read this</button></div>
      </details>
      <div class="imp-dyn"></div>`;
    const copyBtn = box.querySelector("[data-copy]");
    copyBtn.onclick = async () => {
      try { await navigator.clipboard.writeText(prompt); copyBtn.textContent = "Copied"; }
      catch {
        const r = document.createRange();
        r.selectNodeContents(box.querySelector(".imp-prompt"));
        const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);
        copyBtn.textContent = "Selected: press Ctrl+C";
      }
      setTimeout(() => { copyBtn.textContent = "Copy prompt"; }, 2500);
    };
    box.querySelector("[data-read]").onclick = async () => {
      const ta = box.querySelector(".imp-text");
      if (!ta.value.trim() || busy()) return;
      note = "Reading the pasted text…";
      pv = null; ticked = {}; sensitive = false;
      paint();
      try { job = await ctx.api.importText(ta.value); note = ""; ta.value = ""; }
      catch (err) { note = err.detail || String(err.message || err); }
      refresh();
    };
    const input = box.querySelector('input[type="file"]');
    const drop = box.querySelector(".imp-drop");
    input.onchange = () => { if (input.files[0] && !busy()) upload(input.files[0]); input.value = ""; };
    drop.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } };
    drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
    drop.ondragleave = () => drop.classList.remove("over");
    drop.ondrop = (e) => {
      e.preventDefault();
      drop.classList.remove("over");
      const f = e.dataTransfer.files[0];
      if (f && !busy()) upload(f);
    };
  }

  function paint() {
    if (!alive()) return;
    const m = jobMessage(job);
    const active = job && (job.status === "running" || job.status === "paused");
    const drop = box.querySelector(".imp-drop");
    drop.classList.toggle("disabled", !!active);
    box.querySelector('input[type="file"]').disabled = !!active;
    const helps = box.querySelector(".imp-helps");
    if (help && !helps.childElementCount) helps.innerHTML = helpHtml();
    const pre = box.querySelector(".imp-prompt");
    if (prompt && !pre.textContent) pre.textContent = prompt;
    const dyn = box.querySelector(".imp-dyn");
    dyn.innerHTML = `
      ${note ? `<p class="settings-note imp-note">${esc(note)}</p>` : ""}
      ${job ? `
        <div class="imp-job" data-status="${esc(job.status)}">
          <p class="settings-note upd-msg">${esc(m.text)}</p>
          ${m.busy ? `<div class="imp-bar"><i style="width:${m.pct || 0}%"></i></div>` : ""}
          ${previewHtml()}
          <div class="upd-actions">
            ${m.canPreview && pv ? '<button type="button" class="upd-btn primary" data-act="commit">Add to memory</button>' : ""}
            ${m.canResume ? '<button type="button" class="upd-btn primary" data-act="resume">Resume</button>' : ""}
            ${m.canCancel ? `<button type="button" class="upd-btn" data-act="cancel">${job.status === "ready" ? "Discard" : "Cancel"}</button>` : ""}
            ${m.canUndo ? `<button type="button" class="upd-btn" data-act="undo">${armedUndo ? "Confirm: remove it all" : "Undo import"}</button>` : ""}
          </div>
        </div>` : ""}`;
    const root = dyn;
    root.querySelectorAll(".imp-list input[data-key]").forEach((c) => {
      c.onchange = () => { ticked[c.dataset.key] = c.checked; };
    });
    const sens = root.querySelector("[data-sens]");
    if (sens) sens.onchange = () => { sensitive = sens.checked; paint(); };

    const act = (name, fn) => {
      const b = root.querySelector(`[data-act="${name}"]`);
      if (b) b.onclick = async () => {
        b.disabled = true;
        try { await fn(b); } catch (err) { note = err.detail || String(err.message || err); }
        refresh();
      };
    };
    act("commit", async () => {
      note = "Saving…"; paint();
      await ctx.api.importCommit(job.id, commitBody(pv.groups, ticked, sensitive));
      note = ""; pv = null;
    });
    act("cancel", async () => { await ctx.api.importCancel(job.id); pv = null; note = ""; });
    act("resume", () => ctx.api.importResume(job.id));
    const ub = root.querySelector('[data-act="undo"]');
    if (ub) ub.onclick = async () => {
      if (!armedUndo) {
        armedUndo = true; paint();
        setTimeout(() => { if (armedUndo) { armedUndo = false; paint(); } }, 5000);
        return;
      }
      armedUndo = false;
      ub.disabled = true;
      try { await ctx.api.importUndo(job.id); } catch (err) { note = err.detail || String(err.message || err); }
      refresh();
    };
  }

  shell();
  ctx.api.importHelp().then((h) => { help = h.services; prompt = h.prompt || ""; paint(); }).catch(() => {});
  if (file) upload(file); else refresh();
  return { upload };
}

export { serviceName };
