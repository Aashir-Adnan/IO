// Attachments for the ask bar / composer: pictures, files and folders picked with
// the native dialog, shown as removable chips above the field, NEVER auto-sent.
// Deterministic (no model): on send each path goes through the existing library
// flow (POST /files = register + index, the same one "Choose folder…" uses) and the
// message gets one plain line naming what was attached.
//
// Pure model first (tested under node), DOM second.
import { icon } from "./vendor/icons.js";

const base = (p) => String(p).replace(/[\\/]+$/, "").split(/[\\/]/).pop() || String(p);

export function createAttachments() {
  let items = [];                         // {path, kind: image|file|folder, name, err?}
  const subs = new Set();
  const emit = () => subs.forEach((f) => f(items));
  return {
    add(paths, kind) {
      for (const p of paths || []) {
        if (p && !items.some((i) => i.path === p)) items.push({ path: p, kind, name: base(p) });
      }
      emit();
    },
    remove(path) { items = items.filter((i) => i.path !== path); emit(); },
    mark(path, err) { items = items.map((i) => (i.path === path ? { ...i, err } : i)); emit(); },
    clear() { items = []; emit(); },
    list: () => items.slice(),
    get size() { return items.length; },
    subscribe(f) { subs.add(f); return () => subs.delete(f); },
  };
}

// "Attached: a.jpg, b.pdf, Trips (folder)" — one line, fixed wording.
export function attachLine(items) {
  if (!items.length) return "";
  return "Attached: " + items.map((i) => (i.kind === "folder" ? `${i.name} (folder)` : i.name)).join(", ");
}

export function withAttachments(text, items) {
  const line = attachLine(items);
  return line ? `${text.trim()}\n\n${line}`.trim() : text.trim();
}

// Register every chip through the library flow. Resolves to the final message
// text, or null when something was refused (that chip is marked; nothing is sent).
export async function commit(att, text, api) {
  const items = att.list();
  let ok = true;
  for (const it of items) {
    try { await api.registerFile(it.path); att.mark(it.path, ""); }
    catch (e) { ok = false; att.mark(it.path, (e && e.detail) || "IO can't use that one"); }
  }
  return ok ? withAttachments(text, items) : null;
}

const KIND_ICON = { image: "image", file: "file", folder: "folder" };

// The + button, its menu and the chip row. `form` is the field's wrapper; chips
// are inserted just above it. Returns {att, commit(text), destroy}.
export function mountAttach(form, ctx) {
  const att = createAttachments();
  const pick = window.pywebview && window.pywebview.api;
  const can = !!(pick && pick.pick_files);

  const plus = document.createElement("button");
  plus.type = "button"; plus.className = "attach-plus";
  plus.setAttribute("aria-label", "Add pictures, files or a folder");
  plus.setAttribute("aria-haspopup", "menu"); plus.setAttribute("aria-expanded", "false");
  plus.title = "Add pictures, files or a folder";
  plus.innerHTML = icon("plus", { size: 18 });
  form.prepend(plus);

  const chips = document.createElement("div");
  chips.className = "attach-chips"; chips.hidden = true;
  form.parentNode.insertBefore(chips, form);

  const menu = document.createElement("div");
  menu.className = "attach-menu"; menu.setAttribute("role", "menu"); menu.hidden = true;
  menu.innerHTML = [["image", "Pictures", "images"], ["file", "Files", "file"], ["folder", "Folder", "folder"]]
    .map(([k, l, ic]) => `<button type="button" role="menuitem" data-kind="${k}">${icon(ic, { size: 18 })}<span>${l}</span></button>`).join("");
  form.appendChild(menu);

  const close = () => { menu.hidden = true; plus.setAttribute("aria-expanded", "false"); };
  const open = () => { menu.hidden = false; plus.setAttribute("aria-expanded", "true"); menu.querySelector("button").focus(); };
  plus.onclick = () => (menu.hidden ? open() : close());
  const onDoc = (e) => { if (!menu.hidden && !form.contains(e.target)) close(); };
  document.addEventListener("pointerdown", onDoc, true);
  menu.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); plus.focus(); }
  });
  menu.querySelectorAll("button").forEach((b) => {
    if (!can) { b.disabled = true; b.title = "Available in the desktop app"; }
    b.onclick = async () => {
      close();
      const kind = b.dataset.kind;
      try {
        const got = kind === "folder" ? [await pick.pick_folder()] : await pick.pick_files(kind);
        att.add((got || []).filter(Boolean), kind);
      } catch { /* dialog cancelled or unavailable */ }
      plus.focus();
    };
  });

  const paint = (items) => {
    chips.hidden = !items.length;
    chips.innerHTML = items.map((i) => `
      <span class="attach-chip${i.err ? " err" : ""}" title="${i.err ? i.err.replace(/"/g, "&quot;") : i.path.replace(/"/g, "&quot;")}">
        ${icon(KIND_ICON[i.kind] || "file", { size: 14 })}<span class="attach-name">${i.name.replace(/</g, "&lt;")}</span>
        <button type="button" data-path="${i.path.replace(/"/g, "&quot;")}" aria-label="Remove ${i.name.replace(/"/g, "&quot;")}">${icon("x", { size: 12 })}</button>
      </span>`).join("");
    chips.querySelectorAll("button[data-path]").forEach((b) => { b.onclick = () => att.remove(b.dataset.path); });
  };
  att.subscribe(paint);

  return {
    att,
    // → final text (chips registered + named), or null if one was refused
    commit: (text) => commit(att, text, ctx.api),
    done: () => att.clear(),
    destroy() { document.removeEventListener("pointerdown", onDoc, true); },
  };
}
