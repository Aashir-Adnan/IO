// Small shared pieces of the voice UI: listen-back playback and the live bars.
// Listen-back plays what the service kept in memory for the last utterance
// (GET /voice/last/raw|heard); the page keeps nothing.

let current = null;

export async function playLast(which = "heard") {
  stopPlayback();
  const r = await fetch(`/voice/last/${which}`, { cache: "no-store" });
  if (!r.ok) throw new Error("Nothing recorded to play back.");
  const url = URL.createObjectURL(await r.blob());
  const a = new Audio(url);
  current = a;
  const done = () => { URL.revokeObjectURL(url); if (current === a) current = null; };
  a.addEventListener("ended", done); a.addEventListener("error", done);
  await a.play();
  return a;
}

export function stopPlayback() {
  if (current) { try { current.pause(); } catch { /* ignore */ } current = null; }
}

// Bars that show the real recent level, newest on the right. Nothing animates by
// itself: no audio → every bar sits flat.
export function paintBars(bars, history) {
  const n = bars.length, off = history.length - n;
  for (let i = 0; i < n; i++) {
    const v = history[off + i] || 0;
    bars[i].style.transform = `scaleY(${Math.max(0.08, Math.min(1, v * 2.2)).toFixed(3)})`;
  }
}
