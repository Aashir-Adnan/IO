import { icon } from "../vendor/icons.js";
import { statusWord } from "../motion.js";
import { mountAttach } from "../attach.js";

export function Composer(root, { onSend, onMic, onStop, compact = false, placeholder, ctx = null } = {}) {
  const el = document.createElement("div");
  el.className = "composer" + (compact ? " compact" : "");
  el.innerHTML = `
    ${compact ? "" : '<span class="composer-lbl lbl">INPUT</span>'}
    <textarea rows="1" placeholder="${placeholder || "Ask IO anything"}"></textarea>
    <button class="composer-mic" type="button" aria-label="Voice input" title="Voice input">${icon("mic", { size: 18 })}</button>
    <button class="composer-stop" type="button" aria-label="Stop" title="Stop (Esc)" hidden>${icon("stop", { size: 18 })}</button>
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
  // Stop replaces Send while a turn runs; Esc is its shortcut
  const stopBtn = el.querySelector(".composer-stop");
  let busy = false;
  stopBtn.addEventListener("click", () => onStop && onStop());
  // while busy, Esc stops the turn instead of leaving the chat
  const onEsc = (e) => {
    if (!el.isConnected) { document.removeEventListener("keydown", onEsc, true); return; }   // view left
    if (e.key === "Escape" && busy && !e.defaultPrevented) { e.preventDefault(); onStop && onStop(); }
  };
  document.addEventListener("keydown", onEsc, true);   // capture: runs before the shell's Esc = Back

  const setStatus = (text) => {
    if (!text) { statusEl.hidden = true; statusWord(statusTxt, ""); delete statusTxt.dataset.word; return; }
    statusWord(statusTxt, text);   // letters, so motion.css can wave them
    statusEl.hidden = false;
  };

  return {
    setBusy: (b) => {
      busy = b;
      el.classList.toggle("busy", b);
      stopBtn.hidden = !b;
      if (sendBtn) sendBtn.hidden = b;
      if (!b) setStatus("");
    },
    setStatus,
    focus: () => ta.focus(),
    setText: (t) => { ta.value = t; grow(); ta.focus(); ta.setSelectionRange(t.length, t.length); },
    clear: () => { ta.value = ""; grow(); },
  };
}
