// The launch screen's "IO can't start" panel. Inlined into the waiting page
// (runner.waiting_html), so it must be self-contained: no imports, no network.
// `launchView` is pure (tested under node); `mountLaunchFail` is the thin DOM
// layer. Every string is a fixed template: no model is up at this point.

export function fmtBytes(n) {
  n = Number(n) || 0;
  return n >= 1e9 ? (n / 1e9).toFixed(1) + " GB" : Math.round(n / 1e6) + " MB";
}

// fail: BootstrapError.payload(); pull: ModelPuller state or null.
export function launchView(fail, pull) {
  const f = fail || {};
  const view = { headline: f.headline || "Something went wrong.", detail: f.detail || "",
    bar: null, line: "", buttons: [], command: f.command || "" };
  const models = f.models || [];
  const names = models.map((m) => m.name).join(", ");
  const st = pull && pull.state;

  if (st === "pulling") {
    const count = pull.count || 1;
    view.headline = "Downloading " + (pull.model || names) + (count > 1 ? ` (${pull.index} of ${count})` : "");
    view.detail = "";
    view.bar = pull.total ? Math.max(0, Math.min(100, pull.percent || 0)) : 0;
    view.line = pull.total
      ? `${pull.percent || 0}% · ${fmtBytes(pull.completed)} of ${fmtBytes(pull.total)}`
      : "Getting ready…";
    view.buttons = [{ id: "cancel", label: "Cancel" }];
    return view;
  }
  if (st === "done") {
    view.headline = "Downloaded.";
    view.detail = "Starting IO.";
    view.command = "";
    return view;
  }
  if (st === "cancelled") {
    view.detail = pull.message || "";
    view.buttons = [{ id: "pull", label: "Resume download", primary: true }];
    return view;
  }
  if (st === "error") {
    view.detail = pull.message || "";
    view.buttons = pull.error === "ollama_down"
      ? [{ id: "retry", label: "Try again", primary: true }]
      : [{ id: "pull", label: "Try again", primary: true }];
    return view;
  }
  if (f.kind === "pull" && models.length) {
    const one = models.length === 1;
    const size = one && models[0].size ? " · " + models[0].size : "";
    view.buttons = [{ id: "pull", label: (one ? "Download model" : "Download models") + size, primary: true }];
    return view;
  }
  if (f.link) view.buttons.push({ id: "link", label: f.link.label, primary: true });
  if (f.retry !== false) view.buttons.push({ id: "retry", label: "Try again", primary: !f.link });
  return view;
}

// root: the container element; api: () => window.pywebview.api (or null)
export function mountLaunchFail(root, api) {
  let fail = null, pull = null;
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const call = (name, ...args) => { try { const a = api(); return a && a[name] && a[name](...args); } catch (e) {} };
  let sig = "";
  function draw() {
    const v = launchView(fail, pull);
    // Progress ticks several times a second: update the bar in place so the
    // buttons are never rebuilt under the pointer mid-click.
    const next = JSON.stringify([v.headline, v.detail, v.buttons, v.command, v.bar === null]);
    if (next === sig && v.bar !== null) {
      const fill = root.querySelector(".ffill"), bar = root.querySelector(".fbar");
      fill.style.width = v.bar + "%";
      bar.setAttribute("aria-valuenow", String(v.bar));
      root.querySelector(".fline").textContent = v.line;
      return;
    }
    sig = next;
    root.replaceChildren();
    root.append(el("div", "fh", v.headline));
    if (v.detail) root.append(el("div", "fd", v.detail));
    if (v.bar !== null) {
      const bar = el("div", "fbar"), fill = el("div", "ffill");
      fill.style.width = v.bar + "%";
      bar.setAttribute("role", "progressbar");
      bar.setAttribute("aria-valuenow", String(v.bar));
      bar.append(fill);
      root.append(bar, el("div", "fline", v.line));
    }
    if (v.buttons.length) {
      const row = el("div", "fbtns");
      for (const b of v.buttons) {
        const btn = el("button", "fbtn" + (b.primary ? " primary" : ""), b.label);
        btn.type = "button";
        btn.addEventListener("click", () => act(b.id));
        row.append(btn);
      }
      root.append(row);
    }
    if (v.command) {
      const c = el("div", "fcmd");
      c.append(el("span", "fcl", "Or in a terminal"), el("code", "", v.command));
      root.append(c);
    }
  }
  function act(id) {
    if (id === "pull") { pull = { state: "pulling", model: (fail.models[0] || {}).name, index: 1,
      count: fail.models.length, total: 0, percent: 0 }; draw(); call("pull_model"); }
    else if (id === "cancel") call("cancel_pull");
    else if (id === "retry") call("retry");
    else if (id === "link") call("open_link", fail.link.key);
  }
  return {
    fail(p) { fail = typeof p === "string" ? { headline: p, retry: false } : p; pull = null; draw(); },
    pull(s) { pull = s; draw(); },
    clear() { fail = null; pull = null; sig = ""; root.replaceChildren(); },
  };
}
