// The topbar's Back button and breadcrumb: one place, identical in every view.
// Logic lives in nav.js; this only paints it.
import { icon } from "./vendor/icons.js";

const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

export function paintNav(nav, ctx) {
  const back = document.getElementById("nav-back");
  const crumbs = document.getElementById("nav-crumbs");
  const brand = document.querySelector(".topbar-brand");
  if (!back || !crumbs) return;
  back.onclick = () => ctx.back();
  if (brand) { brand.onclick = () => ctx.home(); brand.title = "Home"; }

  const paint = () => {
    const can = nav.canBack();
    back.hidden = !can;
    if (can) {
      const l = nav.backLabel();
      back.innerHTML = `${icon("arrowLeft", { size: 15 })}<span>${esc(l || "Back")}</span>`;
      back.title = `Back to ${l || "the previous screen"} (Esc)`;
      back.setAttribute("aria-label", `Back to ${l || "the previous screen"}`);
    }
    const cs = nav.view === "standby" ? [] : nav.crumbs();
    crumbs.hidden = cs.length === 0;
    crumbs.innerHTML = cs.map((c, i) => i === cs.length - 1
      ? `<span class="nav-crumb now" aria-current="page">${esc(c.label)}</span>`
      : `<button class="nav-crumb" data-i="${i}">${esc(c.label)}</button><i aria-hidden="true">›</i>`).join("");
    crumbs.querySelectorAll("button[data-i]").forEach((b) => { b.onclick = () => nav.jump(+b.dataset.i); });
  };
  nav.subscribe(paint);
  paint();
}
