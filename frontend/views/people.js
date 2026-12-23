// People — the offline face library, inside the Library.
// Faces are found and grouped on this computer only; nothing here talks to
// anything but IO's own service. Opt-in per folder; off until the user starts it.
import { icon } from "../vendor/icons.js";
import { Lightbox } from "../components/lightbox.js";

const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const base = (p) => String(p || "").split(/[\\/]/).filter(Boolean).pop() || p;
const plural = (n, one, many) => `${n.toLocaleString()} ${n === 1 ? one : many || one + "s"}`;

// One honest line about what the background job is doing.
export function progressLine(st) {
  if (!st || !st.enabled) return "";
  const dl = st.models && st.models.download;
  switch (st.state) {
    case "downloading": {
      const pct = dl && dl.total ? Math.round((100 * dl.done) / dl.total) : 0;
      return `Downloading the face models… ${pct}%`;
    }
    case "error": return (dl && dl.error) || "Couldn't download the face models.";
    case "no_folders": return "Choose which folders to look through.";
    case "paused": return `Paused · ${st.analysed} of ${plural(st.photos, "photo")} done`;
    case "waiting": return `Waiting while you chat · ${st.analysed} of ${plural(st.photos, "photo")} done`;
    case "running": return `Looking through photos · ${st.analysed} of ${st.photos}${st.current ? ` · ${st.current}` : ""}`;
    case "idle": return st.photos ? `Up to date · ${plural(st.photos, "photo")} checked` : "No photos in the chosen folders yet.";
    default: return "";
  }
}

export function mountPeople(host, ctx, { onPage } = {}) {
  let st = null;            // /faces/status
  let data = { people: [], hidden: [], other_faces: 0 };
  let roots = [];           // library folders
  let page = null;          // open person page (cluster detail)
  let showHidden = false;
  let showSettings = false;
  let chosen = new Set();   // first-run folder picks
  let timer = null;
  let lastSig = "";
  const api = ctx.api;

  async function refresh(poll = false) {
    try { st = await api.facesStatus(); } catch { st = null; }
    try { roots = ((await api.files()).roots || []).filter((r) => r.kind === "dir"); } catch { roots = []; }
    if (st && st.enabled) {
      try { data = await api.facesPeople(); } catch { /* keep the last */ }
      if (page) { try { page = await api.facesCluster(page.cluster_id); } catch { page = null; } }
    }
    // a poll must never clobber what the user is typing, nor redraw for nothing
    const typing = poll && ((host.contains(document.activeElement) && document.activeElement.tagName === "INPUT")
      || !!host.querySelector(".pp-ask:not([hidden])"));
        if (!typing && (!poll || signature() !== lastSig)) render();
    schedule();
  }

  const signature = () => JSON.stringify([st, data, page, showHidden, showSettings, chosen.size]);

  function schedule() {
    clearTimeout(timer);
    const live = st && st.enabled && ["running", "downloading", "waiting"].includes(st.state);
    timer = setTimeout(() => refresh(true), live ? 3000 : 12000);
  }

  // ── pieces ────────────────────────────────────────────────────────────────
  const cover = (it, big = false) => it.cover_url
    ? `<img class="pp-face${big ? " big" : ""}" src="${it.cover_url}" alt="" loading="lazy">`
    : `<span class="pp-face${big ? " big" : ""} empty">${icon("user", { size: big ? 44 : 30 })}</span>`;

  function bar() {
    const line = progressLine(st);
    const pct = st && st.photos ? Math.round((100 * st.analysed) / st.photos) : 0;
    const dl = st && st.models && st.models.download;
    const dlpct = dl && dl.total ? Math.round((100 * dl.done) / dl.total) : 0;
    const val = st && st.state === "downloading" ? dlpct : pct;
    const live = st && ["running", "downloading"].includes(st.state);
    return `
      <div class="pp-bar">
        <div class="pp-bar-line"><span>${esc(line)}</span>
          ${st && st.enabled && st.state !== "error" && st.folders.length
            ? `<button class="pp-link" data-act="pause">${icon(st.paused ? "play" : "pause", { size: 12 })} ${st.paused ? "Resume" : "Pause"}</button>` : ""}
          ${st && st.state === "error" ? `<button class="pp-link" data-act="retry">Try again</button>` : ""}
        </div>
        ${live || (st && st.state === "waiting") || (st && st.state === "paused")
          ? `<div class="pp-meter" role="progressbar" aria-valuenow="${val}" aria-valuemin="0" aria-valuemax="100"><i style="width:${val}%"></i></div>` : ""}
      </div>`;
  }

  // ── first run / off ────────────────────────────────────────────────────────
  function explainer() {
    const mb = st && st.models ? Math.round(st.models.download_mb) : 39;
    const rows = roots.length
      ? roots.map((r) => `
          <label class="pp-pick"><input type="checkbox" data-root="${esc(r.path)}"${chosen.has(r.path) ? " checked" : ""}>
            ${icon("folder", { size: 15 })}<span title="${esc(r.path)}">${esc(base(r.path))}</span></label>`).join("")
      : `<p class="lib-msg">Add a folder of photos to your library first (Folders, on the left), then come back.</p>`;
    return `
      <div class="pp-intro">
        <div class="pp-intro-icon">${icon("usersThree", { size: 30 })}</div>
        <h2>Find the people in your photos</h2>
        <p>IO can look for faces in the photos you've added to your library and group the ones that look
        like the same person. Name a group and you can ask for “photos of Areeba”.</p>
        <ul class="pp-facts">
          <li><b>Everything stays on this computer.</b> Each face is stored as a list of numbers plus a small
          cropped picture, in IO's own data folder. It's never synced to Google Drive or your phone, never
          uploaded, and not sent to any AI model.</li>
          <li><b>IO only names people you name.</b> It never tries to work out who someone is.</li>
          <li><b>You choose the folders.</b> Nothing is analysed until you turn it on, and you can stop a
          folder, or delete all face data, at any time.</li>
          <li>One-time download of the face models (about ${mb} MB) from the OpenCV project on GitHub; after that it works offline.
          Analysing runs quietly in the background and steps aside while you chat.</li>
        </ul>
        <div class="pp-folders">${rows}</div>
        <div class="pp-intro-act">
          <button class="btn btn-primary pp-start"${chosen.size ? "" : " disabled"}>Turn on for ${chosen.size ? plural(chosen.size, "folder") : "chosen folders"}</button>
        </div>
      </div>`;
  }

  // ── the grid ───────────────────────────────────────────────────────────────
  function tile(it) {
    const named = !!it.name;
    return `
      <div class="pp-tile${named ? "" : " unnamed"}" data-cid="${it.cluster_id}">
        <button class="pp-open" data-cid="${it.cluster_id}" title="${named ? esc(it.name) : "Open this group"}">${cover(it)}</button>
        ${named
          ? `<div class="pp-name">${esc(it.name)}</div>`
          : `<form class="pp-who" data-cid="${it.cluster_id}"><input type="text" placeholder="Who is this?" aria-label="Who is this?" autocomplete="off" maxlength="80"></form>`}
        <div class="pp-count">${plural(it.photos, "photo")}</div>
        <div class="pp-ask" hidden></div>
      </div>`;
  }

  function grid() {
    const named = data.people.filter((p) => p.name);
    const unnamed = data.people.filter((p) => !p.name);
    const empty = !data.people.length && !data.other_faces;
    return `
      ${bar()}
      ${empty ? `<div class="lib-empty">${st && st.state === "idle" || (st && st.analysed && !st.faces)
          ? "No faces found yet. Photos with small, blurred or hidden faces are skipped on purpose."
          : "Faces will appear here as IO looks through your photos."}</div>` : ""}
      ${named.length ? `<h3 class="pp-h">People</h3><div class="pp-grid">${named.map(tile).join("")}</div>` : ""}
      ${unnamed.length ? `<h3 class="pp-h">Not named yet <span>${unnamed.length}</span></h3><div class="pp-grid">${unnamed.map(tile).join("")}</div>` : ""}
      ${data.other_faces ? `<p class="lib-msg pp-other">${plural(data.other_faces, "other face")} seen once, not grouped yet.</p>` : ""}
      ${data.hidden.length ? `
        <button class="pp-link pp-hid" data-act="hidden">${icon("eyeSlash", { size: 13 })} ${showHidden ? "Hide" : "Show"} ${data.hidden.length} hidden ${data.hidden.length === 1 ? "group" : "groups"}</button>
        ${showHidden ? `<div class="pp-grid">${data.hidden.map((it) => `
          <div class="pp-tile"><button class="pp-open" data-cid="${it.cluster_id}">${cover(it)}</button>
          <div class="pp-count">${plural(it.photos, "photo")}</div>
          <button class="pp-link" data-unhide="${it.cluster_id}">Unhide</button></div>`).join("")}</div>` : ""}` : ""}
      ${settings()}`;
  }

  // ── settings (folders, delete) ───────────────────────────────────────────────
  function settings() {
    if (!st || !st.enabled) return "";
    const on = new Set(st.folders.map((f) => f.path));
    const rows = roots.map((r) => `
      <label class="pp-pick"><input type="checkbox" data-folder="${esc(r.path)}"${on.has(r.path) ? " checked" : ""}>
        ${icon("folder", { size: 15 })}<span title="${esc(r.path)}">${esc(base(r.path))}</span></label>`).join("");
    return `
      <div class="pp-settings">
        <button class="pp-link" data-act="settings">${showSettings ? "Hide" : "Folders and data"}</button>
        ${showSettings ? `
          <div class="pp-set-body">
            <div class="pp-set-h">Look for faces in</div>
            ${rows || `<p class="lib-msg">No folders in your library.</p>`}
            <p class="lib-msg">Switching a folder off deletes the faces found in it.</p>
            <div class="pp-danger">
              <button class="btn" data-act="deleteall">Delete all face data</button>
              <span class="pp-confirm" hidden>
                <span>Delete every face, group and name link, and turn this off? The photos aren't touched.</span>
                <button class="btn pp-del-yes">Delete</button><button class="btn pp-del-no">Cancel</button>
              </span>
            </div>
          </div>` : ""}
      </div>`;
  }

  // ── a person's page ─────────────────────────────────────────────────────────
  function personPage() {
    const p = page;
    return `
      <div class="pp-page">
        <div class="pp-page-top">
          <button class="pp-back" title="Back to People">${icon("chevronLeft", { size: 16 })} People</button>
          <span class="pp-spacer"></span>
          <button class="pp-link" data-act="merge">Same person as…</button>
          <button class="pp-link" data-act="hide">${icon("eyeSlash", { size: 13 })} ${p.hidden ? "Unhide" : "Hide"}</button>
        </div>
        <div class="pp-head">
          ${cover({ cover_url: p.faces[0] && p.faces[0].crop_url }, true)}
          <div>
            ${p.name ? `<h2 class="pp-title">${esc(p.name)}</h2>` : `
              <form class="pp-who big" data-cid="${p.cluster_id}"><input type="text" placeholder="Who is this?" aria-label="Who is this?" autocomplete="off" maxlength="80"></form>`}
            <div class="pp-sub">${plural(p.photos_count, "photo")} · ${plural(p.faces_count, "face")}</div>
            <div class="pp-ask" hidden></div>
          </div>
        </div>
        <div class="pp-merge" hidden></div>
        <h3 class="pp-h">Faces <span>Not them? Remove it.</span></h3>
        <div class="pp-strip">${p.faces.map((f) => `
          <div class="pp-chip"><img src="${f.crop_url}" alt="" loading="lazy">
            <button class="pp-x" data-reject="${f.id}" title="Not this person">${icon("x", { size: 11 })}</button></div>`).join("")}</div>
        <h3 class="pp-h">Photos</h3>
        <div class="pp-photos">${p.photos.map((it, i) => `
          <button class="lib-tile pp-photo" data-i="${i}" title="${esc(base(it.path))}">
            <span class="lib-tile-thumb"><img loading="lazy" src="${it.thumb_url}" alt=""></span></button>`).join("")}</div>
      </div>`;
  }

  // ── render + wiring ───────────────────────────────────────────────────────────
  function render() {
    lastSig = signature();
    if (!st) { host.innerHTML = `<div class="lib-empty">People needs file indexing on ([files] enabled in config.toml).</div>`; return; }
    host.innerHTML = `<div class="pp-wrap">${
      !st.enabled ? explainer() : page ? personPage() : `<div class="pp-title-row"><h2 title="People" aria-label="People">${icon("usersThree", { size: 24 })}</h2></div>${grid()}`}</div>`;
    wire();
  }

  function wire() {
    const q = (s) => host.querySelectorAll(s);
    q("[data-root]").forEach((c) => c.onchange = () => {
      c.checked ? chosen.add(c.dataset.root) : chosen.delete(c.dataset.root);
      const b = host.querySelector(".pp-start");
      b.disabled = !chosen.size; b.textContent = chosen.size ? `Turn on for ${plural(chosen.size, "folder")}` : "Turn on for chosen folders";
    });
    const start = host.querySelector(".pp-start");
    if (start) start.onclick = async () => {
      start.disabled = true;
      try {
        await api.facesEnable(true);
        for (const p of chosen) await api.facesFolderAdd(p);
      } catch { /* shown by status */ }
      refresh();
    };
    q("[data-act=pause]").forEach((b) => b.onclick = async () => { st = await api.facesPause(!st.paused); render(); });
    q("[data-act=retry]").forEach((b) => b.onclick = async () => { await api.facesDownload(); refresh(); });
    q("[data-act=hidden]").forEach((b) => b.onclick = () => { showHidden = !showHidden; render(); });
    q("[data-act=settings]").forEach((b) => b.onclick = () => { showSettings = !showSettings; render(); });
    q("[data-unhide]").forEach((b) => b.onclick = async () => { await api.facesHide(+b.dataset.unhide, false); refresh(); });
    q(".pp-open").forEach((b) => b.onclick = async () => {
      try { page = await api.facesCluster(+b.dataset.cid); } catch { return; }
      render();
    });
    q("[data-folder]").forEach((c) => c.onchange = async () => {
      if (c.checked) { await api.facesFolderAdd(c.dataset.folder); return refresh(); }
      if (!window.confirm(`Stop looking for faces in “${base(c.dataset.folder)}” and delete the faces found there?`)) { c.checked = true; return; }
      await api.facesFolderRemove(c.dataset.folder);
      refresh();
    });
    const da = host.querySelector("[data-act=deleteall]");
    if (da) da.onclick = () => {
      da.hidden = true; host.querySelector(".pp-confirm").hidden = false;
      host.querySelector(".pp-del-no").onclick = () => { host.querySelector(".pp-confirm").hidden = true; da.hidden = false; };
      host.querySelector(".pp-del-yes").onclick = async () => {
        await api.facesDeleteAll(); page = null; data = { people: [], hidden: [], other_faces: 0 }; chosen = new Set();
        refresh();
      };
    };
    q(".pp-who").forEach((f) => f.onsubmit = (e) => { e.preventDefault(); name(f, { name: f.querySelector("input").value.trim() }); });

    onPage && onPage(page ? (page.name || "Unnamed") : null);   // → nav levels (library.js)
    if (page) {
      host.querySelector(".pp-back").onclick = () => { page = null; refresh(); };
      host.querySelector("[data-act=hide]").onclick = async () => { await api.facesHide(page.cluster_id, !page.hidden); page = null; refresh(); };
      host.querySelector("[data-act=merge]").onclick = mergePicker;
      q("[data-reject]").forEach((b) => b.onclick = async () => { await api.facesReject(+b.dataset.reject); page = await api.facesCluster(page.cluster_id).catch(() => null); refresh(); });
      q(".pp-photo").forEach((b) => b.onclick = () => {
        const it = page.photos[+b.dataset.i];
        if (it && it.raw_url) Lightbox({ raw_url: it.raw_url, kind: it.media_kind === "video" ? "video" : "image" });
      });
    }
  }

  // Name a group. A name that matches more than one known person asks first.
  async function name(form, body) {
    const cid = +form.dataset.cid;
    const ask = form.closest(".pp-tile, .pp-head").querySelector(".pp-ask");
    if (!body.name && body.person_id == null) return;
    try {
      const r = await api.facesName(cid, body);
      page = page && page.cluster_id === cid ? await api.facesCluster(r.cluster_id) : page;
      refresh();
    } catch (e) {
      if (e.status === 409 && e.data && e.data.candidates) {
        ask.hidden = false;
        ask.innerHTML = `<div class="pp-ask-q">${esc(e.data.message || "Is this someone IO knows?")}</div>` +
          e.data.candidates.map((c) => `<button class="chip person" data-pid="${c.id}">${esc(c.name)}</button>`).join("") +
          `<button class="chip" data-new>New person “${esc(body.name)}”</button>`;
        ask.querySelectorAll("[data-pid]").forEach((b) => b.onclick = () => name(form, { person_id: +b.dataset.pid }));
        ask.querySelector("[data-new]").onclick = () => name(form, { name: body.name, create: true });
      } else {
        ask.hidden = false; ask.textContent = e.detail || "Couldn't save that name.";
      }
    }
  }

  function mergePicker() {
    const box = host.querySelector(".pp-merge");
    if (!box.hidden) { box.hidden = true; return; }
    const others = data.people.concat(data.hidden).filter((p) => p.cluster_id !== page.cluster_id
      && !(p.person_id && page.person_id && p.person_id !== page.person_id));
    box.hidden = false;
    box.innerHTML = others.length
      ? `<div class="pp-set-h">Choose the group that's the same person — they'll be joined.</div>
         <div class="pp-grid small">${others.map((o) => `
           <button class="pp-tile pp-pickme" data-into="${o.cluster_id}">${cover(o)}<div class="pp-name">${esc(o.name || "Not named")}</div></button>`).join("")}</div>`
      : `<p class="lib-msg">There are no other groups to join.</p>`;
    box.querySelectorAll("[data-into]").forEach((b) => b.onclick = async () => {
      const keep = +b.dataset.into;
      try { await api.facesMerge(page.cluster_id, keep); page = await api.facesCluster(keep); } catch (e) { box.textContent = e.detail || "Couldn't join those."; return; }
      refresh();
    });
  }

  refresh();
  host._cleanup = () => clearTimeout(timer);
  return { refresh, closePage: () => { page = null; refresh(); }, cleanup: () => clearTimeout(timer) };
}
