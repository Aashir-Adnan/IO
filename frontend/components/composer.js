import { icon } from "../vendor/icons.js";
import { statusWord } from "../motion.js";
import { mountAttach } from "../attach.js";

export function Composer(root, { onSend, onMic, compact = false, placeholder, ctx = null } = {}) {
  const el = document.createElement("div");
  el.className = "composer" + (compact ? " compact" : "");
  el.innerHTML = `
    ${compact ? "" : '<span class="composer-lbl lbl">INPUT</span>'}
    <textarea rows="1" placeholder="${placeholder || "Ask IO anything"}"></textarea>
    <button class="composer-mic" type="button" aria-label="Voice input" title="Voice input">${icon("mic", { size: 18 })}</button>
    ${compact ? `<button class="composer-send" type="button" aria-label="Send" title="Send">${icon("arrowUp", { size: 18 })}</button>` : ""}
    <div class="composer-status" hidden>
      <span class="composer-status-spin"></span>
      <span class="composer-status-txt"></span>
    </div>
  `;
  root.appendChild(el);

  const ta = el.querySelector("textarea");
  const statusEl = el.querySelector(".composer-status");
  const statusTxt = el.querySelector(".composer-status-txt");
  const grow = () => { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 120) + "px"; };
  ta.addEventListener("input", grow);
  grow();

  // the + menu (pictures, files, a folder); chips sit above the field
  const attach = ctx ? mountAttach(el, ctx) : null;
  const send = async () => {
    const v = ta.value.trim();
    if (!v) return;
    let text = v;
    if (attach) {
      text = await attach.commit(v);        // null: a chip was refused, nothing is sent
      if (text === null) return;
      attach.done();
    }
    ta.value = ""; grow();
    onSend && onSend(text);
  };
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  });
  el.querySelector(".composer-mic").addEventListener("click", () => onMic && onMic());
  const sendBtn = el.querySelector(".composer-send");
  if (sendBtn) sendBtn.addEventListener("click", send);

  const setStatus = (text) => {
    if (!text) { statusEl.hidden = true; statusWord(statusTxt, ""); delete statusTxt.dataset.word; return; }
    statusWord(statusTxt, text);   // letters, so motion.css can wave them
    statusEl.hidden = false;
  };

  return {
    setBusy: (b) => {
      el.classList.toggle("busy", b);
      if (!b) setStatus("");
    },
    setStatus,
    focus: () => ta.focus(),
    setText: (t) => { ta.value = t; grow(); ta.focus(); ta.setSelectionRange(t.length, t.length); },
    clear: () => { ta.value = ""; grow(); },
  };
}
