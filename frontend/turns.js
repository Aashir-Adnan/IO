// Which chat does a reply belong to?
//
// The /ws turn socket answers strictly in send order (one turn at a time per
// socket), so in-flight turns are a FIFO queue. Starting a new chat or
// switching to another one bumps the "epoch": a turn sent in an earlier epoch
// is stale — its reply is already saved in its own conversation by the
// service, so the view only refreshes the history and must not render it, adopt
// its conversation id, or change the header title.
export function createTurns() {
  let epoch = 0;
  const queue = [];
  return {
    get epoch() { return epoch; },
    // a new chat / another chat is now current
    switchChat() { epoch += 1; return epoch; },
    // a turn was sent from the current chat
    sent(conversationId = null) {
      const t = { epoch, conversationId };
      queue.push(t);
      return t;
    },
    // the turn the next progress / answer / error frame belongs to
    head() { return queue[0] || null; },
    isStale(t) { return !!t && t.epoch !== epoch; },
    // an answer or error frame closes the oldest turn (or a given one, for the
    // HTTP fallback, whose replies can come back in any order)
    finish(t) {
      const i = t ? queue.indexOf(t) : 0;
      if (i < 0 || !queue.length) return t || null;
      return queue.splice(i, 1)[0];
    },
    // is a turn of the current chat still waiting for its reply?
    pendingHere() { return queue.some((t) => t.epoch === epoch); },
    // the socket dropped: nothing in flight will answer any more
    clear() { const n = queue.filter((t) => t.epoch === epoch).length; queue.length = 0; return n; },
  };
}

// The header title after a reply: always the title of the conversation the
// reply landed in. Only when it is the same conversation and the service sent
// no title does the previous one stay.
export function titleAfter(prev, frame) {
  const t = frame.conversation_title || null;
  if (t) return t;
  return prev.conversationId === frame.conversation_id ? (prev.conversationTitle || null) : null;
}

// What the header shows before the first reply of a brand-new chat: the
// service titles a conversation with its first user message (trimmed, 80
// chars), so mirror that rule instead of showing a stale title.
export function provisionalTitle(text) {
  return String(text || "").trim().slice(0, 80) || null;
}

// One calm line. The service's message is shown only when it reads like a
// sentence for people (short, one line); anything else — a stack trace, a
// validation dump — gets the fixed fallback.
export function errorLine(msg) {
  const m = String(msg || "").trim();
  return m && m.length <= 140 && !/[\n{}[\]<>]|Traceback|Error:/.test(m)
    ? m : "Something went wrong on my side. Try that again in a moment.";
}
