// The global sidebar: new chat, the main views, the chat list and Account, on
// every view; collapsible to a slim icon rail (remembered; default by window
// width). Pure helpers first (tested under node), DOM second.
import { icon } from "./vendor/icons.js";
import { HistoryList, newChat } from "./components/history.js";

export const RAIL_W = 56;
export const WIDE = 1100;          // ≥ this wide → open by default, narrower → rail

// The user's saved choice wins; otherwise follow the window width.
export function initialMode(saved, width) {
  if (saved === "open" || saved === "rail") return saved;
  return width >= WIDE ? "open" : "rail";
}

// Views that bring their own second-level sidebar start the global one as a rail
// (never overriding a manual toggle made while in the view).
export const SELF_NAV_VIEWS = new Set(["library"]);
export function effectiveMode(mode, view, manualInView) {
  if (manualInView) return mode;
  return mode === "open" && SELF_NAV_VIEWS.has(view) ? "rail" : mode;
}

export const NAV = [
  { id: "standby", view: "standby", icon: "house", label: "Home" },
  { id: "galaxy", view: "galaxy", icon: "planet", label: "Galaxy" },
  { id: "library", view: "library", icon: "folder", label: "Library" },
  { id: "people", view: "library", people: true, icon: "usersThree", label: "People" },
  { id: "records", view: "records", icon: "brain", label: "Memory" },
  { id: "tasks", view: "tasks", icon: "listChecks", label: "Tasks" },
];

// which nav item is current (People = Library showing People)
export function activeNav(view, levels) {
  if (view === "library") return levels && levels[0] && levels[0].id === "people" ? "people" : "library";
  if (view === "talk" || view === "conversation") return "";
  return (NAV.find((n) => n.view === view) || {}).id || "";
}

export function mountSidebar(ctx, { saved } = {}) {
  const el = document.getElementById("sidebar");
  const view = document.getElementById("view");
  const account = document.getElementById("account");
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  let mode = initialMode(saved, window.innerWidth);
  let manual = false;             // toggled by hand while in the current view
  let shown = null;

  el.innerHTML = `
    <div class="sb-top">
      <button class="sb-toggle" type="button" aria-label="Collapse sidebar" aria-expanded="true" title="Collapse sidebar (Ctrl+B)">${icon("sidebar", { size: 20 })}</button>
    </div>
    <button class="sb-item sb-new" type="button" aria-label="New chat" title="New chat">${icon("plus", { size: 20 })}<span class="sb-l">New chat</span></button>
    <nav class="sb-nav" aria-label="Views">
      ${NAV.map((n) => `<button class="sb-item" type="button" data-nav="${n.id}" aria-label="${n.label}" title="${n.label}">${icon(n.icon, { size: 20 })}<span class="sb-l">${n.label}</span></button>`).join("")}
    </nav>
    <div class="sb-chats" aria-label="Chats"></div>
    <div class="sb-foot"></div>`;
  el.querySelector(".sb-foot").appendChild(account);

  const chats = HistoryList(el.querySelector(".sb-chats"), ctx);
  ctx.refreshChats = () => chats.refresh();

  el.querySelector(".sb-new").onclick = () => newChat(ctx);
  el.querySelectorAll("[data-nav]").forEach((b) => {
    b.onclick = () => {
      const n = NAV.find((x) => x.id === b.dataset.nav);
      if (n.people) { ctx._libMode = "people"; window.dispatchEvent(new CustomEvent("io:library-mode", { detail: "people" })); }
      else if (n.id === "library") { ctx._libMode = "files"; window.dispatchEvent(new CustomEvent("io:library-mode", { detail: "files" })); }
      n.id === "standby" ? ctx.home() : ctx.goto(n.view);
    };
  });

  const toggleBtn = el.querySelector(".sb-toggle");

  // Layout switches at once (one layout); the motion is compositor-only:
  // the content slides by its own width change (transform) and the sidebar
  // is revealed by a clip. No per-frame layout, canvases resize once.
  function apply(next, { animate = true, remember = false } = {}) {
    const prev = el.dataset.mode;
    if (next === prev) return;
    const d = (parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--pane-w")) || 264) - RAIL_W;
    el.dataset.mode = next;
    toggleBtn.setAttribute("aria-expanded", String(next === "open"));
    const t = next === "open" ? "Collapse sidebar (Ctrl+B)" : "Expand sidebar (Ctrl+B)";
    toggleBtn.title = t; toggleBtn.setAttribute("aria-label", next === "open" ? "Collapse sidebar" : "Expand sidebar");
    el.inert = false;
    if (animate && prev && !reduced() && view.animate) {
      const opening = next === "open";
      view.animate([{ transform: `translateX(${opening ? -d : d}px)` }, { transform: "none" }],
        { duration: 240, easing: "cubic-bezier(.32,.72,0,1)" });
      if (opening) el.animate([{ clipPath: `inset(0 ${d}px 0 0)` }, { clipPath: "inset(0 0 0 0)" }],
        { duration: 240, easing: "cubic-bezier(.32,.72,0,1)" });
    }
    if (remember) ctx.api.saveUiPrefs({ sidebar: next }).catch(() => { /* a per-launch default is fine */ });
  }

  function reconcile() {
    const v = ctx.store.get().view;
    if (v !== shown) { shown = v; manual = false; }
    apply(effectiveMode(mode, v, manual));
    const act = activeNav(v, ctx.nav.levels);
    el.querySelectorAll("[data-nav]").forEach((b) => {
      const on = b.dataset.nav === act;
      b.classList.toggle("on", on);
      if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    el.querySelector(".sb-new").classList.toggle("on", false);
  }

  function toggle() {
    const cur = el.dataset.mode;
    mode = cur === "open" ? "rail" : "open";
    manual = true;
    apply(mode, { remember: true });
  }
  toggleBtn.onclick = toggle;
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b") { e.preventDefault(); toggle(); }
  });

  el.dataset.mode = "";
  reconcile();
  ctx.store.subscribe(reconcile);
  ctx.nav.subscribe(reconcile);
  return { toggle, refresh: () => chats.refresh() };
}
