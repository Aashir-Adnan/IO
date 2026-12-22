// Streamed speech: the server sends one WAV per sentence as NDJSON
// ({"audio_b64"} lines, then {"done": true, ...} or {"error"}); each chunk is
// decoded and scheduled right after the previous one, so playback starts after
// the first sentence while the rest is still being made. Every chunk the server
// sends is played; nothing is dropped or cut here.

// Split a growing NDJSON buffer into parsed lines plus the unfinished tail.
export function takeLines(buf) {
  const parts = buf.split("\n");
  const rest = parts.pop();
  return { lines: parts.filter((l) => l.trim()).map((l) => JSON.parse(l)), rest };
}

// The test box's length check: over the cap is a clear message, never a silent cut.
export function lengthStatus(text, max) {
  const n = text.length;
  const fmt = (x) => x.toLocaleString("en-US");
  return {
    chars: n,
    over: n > max,
    message: n > max
      ? `That's ${fmt(n)} characters; the box takes up to ${fmt(max)}. Shorten it, because IO never cuts text off silently.`
      : "",
  };
}

export function createSpeechPlayer() {
  let ac = null, gen = 0, sources = [], reader = null;

  function stop() {
    gen++;
    for (const s of sources) { try { s.stop(); } catch { /* already ended */ } }
    sources = [];
    if (reader) { reader.cancel().catch(() => {}); reader = null; }
  }

  // POST `body` to `url` and play what streams back. Resolves with the server's
  // summary (+ firstAudioMs) once the last sentence has finished playing, or null
  // if stop() / a newer play() superseded it. Rejects with .status/.detail.
  async function play(url, body, { onFirstAudio } = {}) {
    stop();
    const mine = gen;
    ac = ac || new (window.AudioContext || window.webkitAudioContext)();
    if (ac.state === "suspended") await ac.resume();
    const t0 = performance.now();
    const r = await fetch(url, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
    });
    if (!r.ok) {
      let detail = "";
      try { detail = (await r.json()).detail; } catch { /* no body */ }
      const err = new Error(detail || r.statusText);
      err.status = r.status; err.detail = typeof detail === "string" ? detail : "";
      throw err;
    }
    reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "", next = 0, summary = null, firstAudioMs = null;
    for (;;) {
      const { done, value } = await reader.read();
      if (mine !== gen) return null;
      if (value) buf += dec.decode(value, { stream: true });
      if (done) buf += "\n";
      const { lines, rest } = takeLines(buf);
      buf = rest;
      for (const ev of lines) {
        if (ev.error) throw new Error(ev.error);
        if (ev.done) { summary = ev; continue; }
        const bytes = Uint8Array.from(atob(ev.audio_b64), (c) => c.charCodeAt(0));
        const chunk = await ac.decodeAudioData(bytes.buffer);
        if (mine !== gen) return null;
        const src = ac.createBufferSource();
        src.buffer = chunk;
        src.connect(ac.destination);
        const at = Math.max(ac.currentTime + 0.03, next);
        src.start(at);
        next = at + chunk.duration;
        sources.push(src);
        if (firstAudioMs === null) {
          firstAudioMs = Math.round(performance.now() - t0);
          if (onFirstAudio) onFirstAudio(firstAudioMs);
        }
      }
      if (done) break;
    }
    // everything is queued; wait for the last sentence to finish playing
    while (mine === gen && ac.currentTime < next - 0.02) {
      await new Promise((res) => setTimeout(res, 100));
    }
    if (mine !== gen) return null;
    reader = null;
    return { ...(summary || {}), firstAudioMs };
  }

  return { play, stop };
}
