// What Account → Import says, given GET /import/{id} and its preview.
// Pure so it can be tested (tests/test_frontend_imports.py).

const SERVICE = { chatgpt: "ChatGPT", claude: "Claude", gemini: "Gemini", paste: "pasted text" };

export function serviceName(s) { return SERVICE[s] || s || "export"; }

const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;

// "14 people (3 match existing), 6 places, 52 facts"
export function previewSummary(s) {
  if (!s) return "";
  const parts = [];
  const withMatch = (n, m, one, many) =>
    plural(n, one, many) + (m ? ` (${m} match existing)` : "");
  if (s.people) parts.push(withMatch(s.people, s.people_match, "person", "people"));
  if (s.places) parts.push(withMatch(s.places, s.places_match, "place"));
  if (s.items) parts.push(plural(s.items, "thing"));
  if (s.occasions) parts.push(plural(s.occasions, "date"));
  parts.push(plural(s.facts || 0, "fact"));
  return parts.join(", ");
}

// one line under the drop zone for a job, plus which buttons apply
export function jobMessage(j) {
  if (!j) return { text: "", busy: false };
  const name = serviceName(j.service);
  const st = j.stats || {};
  switch (j.status) {
    case "running": {
      const pct = j.total_batches ? Math.round((100 * j.done_batches) / j.total_batches) : 0;
      return {
        text: `Reading ${j.service === "paste" ? "the pasted text" : `your ${name} export`}: ${j.done_batches} of ${plural(j.total_batches, "batch", "batches")} done.`,
        busy: true, pct, canCancel: true,
      };
    }
    case "paused":
      return { text: `Paused: ${j.error || "the model isn't reachable."}`, busy: false, canResume: true, canCancel: true };
    case "ready":
      return { text: `${name}: ${reduction(st)}`, busy: false, canPreview: true, canCancel: true };
    case "committed": {
      const a = (j.result && j.result.added) || {};
      return { text: `Added from ${name}: ${addedText(a)}.`, busy: false, canUndo: true };
    }
    case "undone":
      return { text: `${name} import undone. Everything it added was removed.`, busy: false };
    case "cancelled":
      return { text: `${name} import cancelled.`, busy: false };
    default:
      return { text: j.error || `${name} import failed.`, busy: false };
  }
}

// "Kept 12 of 161 messages (1 model call)"
export function reduction(st) {
  if (!st || st.user_messages == null) return "";
  const calls = st.batches || 0;
  return `kept ${st.kept} sentence${st.kept === 1 ? "" : "s"} from ${plural(st.user_messages, "message")} ` +
    `(${plural(calls, "model call")}).`;
}

export function addedText(a) {
  const out = [];
  if (a.records) out.push(plural(a.records, "fact"));
  if (a.people) out.push(plural(a.people, "new person", "new people"));
  if (a.places) out.push(plural(a.places, "new place"));
  if (a.items) out.push(plural(a.items, "new thing"));
  if (a.occasions) out.push(plural(a.occasions, "new date"));
  return out.length ? out.join(", ") : "nothing new";
}

// The commit body from the preview groups and the user's ticks.
// `ticked` maps key -> bool (missing = the server's default).
export function commitBody(groups, ticked, includeSensitive) {
  const isOn = (it) => (it.key in ticked ? ticked[it.key] : it.checked);
  const excluded = [];
  for (const g of ["people", "places", "items", "occasions"]) {
    for (const it of groups[g] || []) if (!isOn(it)) excluded.push(it.key);
  }
  const picked = (groups.facts || [])
    .filter((f) => isOn(f) && (!f.sensitive || includeSensitive))
    .map((f) => f.key);
  return { excluded, picked, include_sensitive: !!includeSensitive };
}

// Files IO can read: decided before the upload so a wrong drop says why at once.
export function looksLikeExport(name) {
  return /\.(zip|json|html?)$/i.test(name || "");
}
