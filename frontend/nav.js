// IO's navigation model (pure logic, tested under node; see tests/test_frontend_nav.py).
//
// One rule: Back goes up exactly one level.
//   1. out of a drill-down the view registered (a Galaxy planet, a member, a person's page),
//   2. then to the view you came from,
//   3. and never past Home (Home is the root; going Home forgets the trail).
// Revisiting a view already in the trail pops back to it instead of growing a loop
// (Galaxy → Memory → Galaxy → … stays two deep). Esc, the topbar Back button, Alt+←
// and the mouse's back button all call the same back().

export const HOME = "standby";
export const VIEW_TITLES = {
  standby: "Home", talk: "Listening", conversation: "Chat", library: "Library",
  records: "Memory", tasks: "Tasks", galaxy: "Galaxy",
};
const title = (v) => VIEW_TITLES[v] || v;

export function createNav(initial = HOME) {
  let stack = [{ view: initial, levels: [] }];
  const subs = new Set();
  const top = () => stack[stack.length - 1];
  const notify = () => subs.forEach((f) => f());

  const nav = {
    get view() { return top().view; },
    get levels() { return top().levels; },
    get depth() { return stack.length; },
    subscribe(f) { subs.add(f); return () => subs.delete(f); },

    // Open a view. Returns false when it is already the current one.
    go(view) {
      if (view === top().view) return false;
      if (view === HOME) stack = [{ view: HOME, levels: [] }];
      else {
        const i = stack.findIndex((e) => e.view === view);
        if (i >= 0) { stack.length = i + 1; top().levels = []; }
        else stack.push({ view, levels: [] });
      }
      notify();
      return true;
    },

    // The current view's drill-down trail, outermost first: [{id, label, back}].
    setLevels(levels) { top().levels = (levels || []).slice(); notify(); },

    canBack() { return top().levels.length > 0 || stack.length > 1; },

    // → "level" | "view" | null (nothing left: already Home).
    back() {
      const t = top();
      if (t.levels.length) {
        const lv = t.levels[t.levels.length - 1];
        t.levels = t.levels.slice(0, -1);       // the handler re-syncs via setLevels
        try { lv.back && lv.back(); } catch { /* a stale handler must not strand the user */ }
        notify();
        return "level";
      }
      if (stack.length > 1) { stack.pop(); notify(); return "view"; }
      return null;
    },

    // Where Back goes, for the button's label.
    backLabel() {
      const t = top();
      if (t.levels.length) return t.levels.length > 1 ? t.levels[t.levels.length - 2].label : title(t.view);
      return stack.length > 1 ? title(stack[stack.length - 2].view) : "";
    },

    // This view's trail: [{label}] = the view, then its drill-downs.
    crumbs() { return [{ label: title(top().view) }, ...top().levels.map((l) => ({ label: l.label, id: l.id }))]; },

    // Click a crumb: unwind drill-downs to it (index 0 = the view itself).
    jump(i) { while (top().levels.length > Math.max(0, i)) { if (!nav.back()) break; } },
  };
  return nav;
}
