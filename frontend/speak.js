// Which replies IO says aloud, and what to tell the user when it can't.
// Pure (node-testable); app.js does the playing.

// A typed reply is spoken when auto_speak is "always". Voice and wake replies have
// their own paths (listening.js, wake.js), so a voice turn is never spoken twice.
// Errors and cards-only frames (no text) are never spoken.
export function shouldSpeakTyped(mode, frame, voiceTurn) {
  return mode === "always" && !voiceTurn && !!frame && frame.kind !== "error" && frame.type !== "error"
    && typeof frame.text === "string" && frame.text.trim() !== "";
}

// The one-line hint for a failed /voice/speak, or null when nothing should show.
export function speakHint(err) {
  if (!err || err.name === "AbortError") return null;
  if (err.status === 409) return "IO can't speak yet: its voice needs a one-time download. Open Settings → Voice.";
  return "IO couldn't speak that reply. Check Settings → Voice.";
}
