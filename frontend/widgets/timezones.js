import { icon } from "../vendor/icons.js";
import { esc } from "./util.js";
import { isValidZone, zoneInfo } from "./tz.js";

const local = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
const defaults = () => [...new Set([local(), "UTC", "America/New_York", "Europe/London"])];

// World clocks: just city + time. The header's pencil opens "manage": remove
// rows and add a city (IANA zone). Computed in the browser; no network.
export function mountTimezones(el, ctx, { settings, tools }) {
  let managing = false;
  const zones = () => (settings.get().zones && settings.get().zones.length ? settings.get().zones : defaults());
  const listId = "tz-list-" + Math.random().toString(36).slice(2, 7);
  el.innerHTML = `<div class="tz"><div class="tz-rows"></div>
    <form class="tz-add" hidden><input class="w-input" list="${listId}" placeholder="Add a city, e.g. Tokyo" autocomplete="off" />
    <datalist id="${listId}"></datalist></form></div>`;
  const root = el.firstElementChild, rows = el.querySelector(".tz-rows"), form = el.querySelector(".tz-add");
  const input = form.querySelector("input");
  let all = [];
  try { all = Intl.supportedValuesOf("timeZone"); } catch { /* older engine: free text only */ }
  form.querySelector("datalist").innerHTML = all.map((z) => `<option value="${esc(z)}"></option>`).join("");

  // "tokyo" -> "Asia/Tokyo"; a full zone name passes through
  const resolve = (q) => {
    const t = q.trim().replace(/ /g, "_");
    if (isValidZone(t) && t.includes("/")) return t;
    const hit = all.find((z) => z.split("/").pop().toLowerCase() === t.toLowerCase());
    return hit || (isValidZone(t) ? t : null);
  };

  const paint = () => {
    const now = new Date();
    root.classList.toggle("managing", managing);
    rows.innerHTML = zones().map((z) => {
      const i = zoneInfo(z, now);
      return `<div class="tz-row" data-zone="${esc(z)}">
        <span class="tz-city">${esc(i.city)}</span>
        <span class="tz-time">${esc(i.time)}</span>
        ${managing ? `<button class="tz-x" type="button" aria-label="Remove ${esc(i.city)}">${icon("x", { size: 12 })}</button>` : ""}
      </div>`;
    }).join("");
    form.hidden = !managing;
  };

  if (tools) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "wcard-act"; b.title = "Manage cities"; b.setAttribute("aria-label", "Manage cities");
    const face = () => { b.innerHTML = icon(managing ? "check" : "plus", { size: 14 }); };
    b.onclick = () => { managing = !managing; face(); paint(); if (managing) setTimeout(() => input.focus(), 30); };
    face();
    tools.prepend(b);
  }
  rows.addEventListener("click", (e) => {
    const b = e.target.closest(".tz-x");
    if (!b) return;
    const z = b.closest(".tz-row").dataset.zone;
    settings.set({ ...settings.get(), zones: zones().filter((x) => x !== z) });
    paint();
  });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const z = resolve(input.value);
    if (!z || zones().includes(z)) { input.classList.add("bad"); return; }
    input.classList.remove("bad");
    settings.set({ ...settings.get(), zones: [...zones(), z] });
    input.value = "";
    paint();
  });
  paint();
  const timer = setInterval(paint, 15000);
  return () => clearInterval(timer);
}
