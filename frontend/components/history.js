import { icon } from "../vendor/icons.js";

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

export function groupLabel(iso, now = new Date()) {
  const d = new Date(iso);
  const sameDay = (a, b) => a.toDateString() === b.toDateString();
  if (sameDay(d, now)) return "TODAY";
  const y = new Date(now); y.setDate(y.getDate() - 1);
  if (sameDay(d, y)) return "YESTERDAY";
  return "EARLIER";
}

export function relTime(iso) {
  const d = new Date(iso);
  const now = new Date();
  const mins = Math.round((now - d) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs} hr ago`;
  return d.toLocaleDateString([], { day: "numeric", month: "short" });
}

// New chat takes effect at once: a reply still on its way finishes into its own
// conversation (turns.js marks it stale) and the next question goes to the new one.
export async function newChat(ctx) {
  try {
    const { conversation_id } = await ctx.api.newConversation();
    ctx.turns && ctx.turns.switchChat();
    ctx.store.set({ conversationId: conversation_id, conversationTitle: null, transcript: [], view: "standby" });
    ctx.refreshChats && ctx.refreshChats();
  } catch { /* ignore */ }
}

// The chat list (lives in the global sidebar). `onPick` fires after a chat is
// loaded into the store; a mounted conversation view re-hydrates via ctx.onChatPicked.
export function HistoryList(el, ctx, { onPick } = {}) {
  async function render() {
    let convs = [];
    try { convs = await ctx.api.conversations(); } catch { /* offline */ }
    const active = ctx.store.get().conversationId;

    const groups = {};
    for (const c of convs) (groups[groupLabel(c.last_at)] ||= []).push(c);
    const order = ["TODAY", "YESTERDAY", "EARLIER"].filter((g) => groups[g]);

    el.innerHTML = `
      <div class="history-list">
        ${order.map((g) => `
          <div class="history-group">${g}</div>
          ${groups[g].map((c) => `
            <button class="history-item${c.id === active ? " on" : ""}" data-id="${c.id}">
              <div class="hi-title">${esc(c.title || "Untitled")}</div>
            </button>`).join("")}
        `).join("") || `<div class="history-group">NO CHATS YET</div>`}
      </div>`;

    const byId = new Map(convs.map((c) => [c.id, c]));
    el.querySelectorAll(".history-item").forEach((b) => {
      b.onclick = async () => {
        const id = +b.dataset.id;
        try {
          const { messages } = await ctx.api.conversation(id);
          const transcript = messages.slice().reverse().map((m) => ({
            role: m.role === "assistant" ? "io" : m.role,
            text: m.text, shape: "text", cards: [],
          }));
          if (id !== ctx.store.get().conversationId) ctx.turns && ctx.turns.switchChat();
          const title = (byId.get(id) || {}).title || null;
          ctx.store.set({ conversationId: id, conversationTitle: title, transcript, view: "conversation" });
          render();
          ctx.onChatPicked && ctx.onChatPicked();
          onPick && onPick();
        } catch { /* ignore */ }
      };
    });
  }

  render();
  return { refresh: render };
}
