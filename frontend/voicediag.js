// Which step of the voice path is failing? Deterministic checks on the numbers the
// page already has (mic level per frame, the service's level reports, words,
// the final stats) — no model. voiceinput.js feeds it; the ask bar draws it.
//
// steps: mic → speech → transcribing → transcript, each "wait" | "ok" | "fail".

const DEAD_AFTER_MS = 1200;    // no signal at all for this long after starting = dead mic
const QUIET_AFTER_MS = 3000;   // never louder than QUIET_LEVEL by now (and no words) = too quiet
const QUIET_LEVEL = 0.04;
const SPEECH_LEVEL = 0.08;

export const TEXT = {
  noAudio: "No audio from the microphone.",
  quiet: "The audio is too quiet. Check the microphone or move closer.",
  clipping: "The audio is too loud and distorting.",
  notReaching: "The microphone works, but no audio is reaching IO.",
  empty: "Heard speech, but transcription returned nothing.",
  failed: (why) => `Transcription failed: ${why || "unknown error"}`,
};

export function createDiag(clock = () => performance.now()) {
  let t0 = 0, samples = 0, maxLevel = 0, heard = false, words = "", transcribing = false;
  let srvBytes = null, srvSeen = false;

  const elapsed = () => clock() - t0;
  const api = {
    reset() { t0 = clock(); samples = 0; maxLevel = 0; heard = false; words = ""; transcribing = false; srvBytes = null; srvSeen = false; },
    sample(level) { samples++; if (level > maxLevel) maxLevel = level; if (level > SPEECH_LEVEL) heard = true; },
    server(bytes) { srvSeen = true; srvBytes = bytes; },
    text(t) { words = t || ""; if (words) heard = true; },
    transcribing(on) { transcribing = on; },
    get heard() { return heard; },
    get maxLevel() { return maxLevel; },

    // live failure while recording (mic dead / too quiet / audio not reaching IO), else null
    live() {
      const t = elapsed();
      if (t >= DEAD_AFTER_MS && maxLevel === 0) return { code: "no_audio", text: TEXT.noAudio };
      if (srvSeen && t >= 2500 && maxLevel > 0 && srvBytes === 0) return { code: "not_reaching", text: TEXT.notReaching };
      if (t >= QUIET_AFTER_MS && maxLevel < QUIET_LEVEL && !words) return { code: "too_quiet", text: TEXT.quiet };
      return null;
    },

    // the verdict once recording ended: { transcript, error, stats }
    verdict({ transcript = "", error = null, stats = null } = {}) {
      if (error) return { code: "failed", text: TEXT.failed(error) };
      if ((transcript || "").trim()) return null;
      if (stats && stats.verdict === "no_audio" || (maxLevel === 0 && elapsed() >= DEAD_AFTER_MS)) return { code: "no_audio", text: TEXT.noAudio };
      if (stats && stats.verdict === "too_quiet") return { code: "too_quiet", text: TEXT.quiet };
      if (stats && stats.verdict === "clipping") return { code: "clipping", text: TEXT.clipping };
      if (heard || (stats && stats.speech_ratio > 0.1)) return { code: "empty", text: TEXT.empty };
      return null;            // nothing said: the plain "didn't catch anything"
    },

    steps(state) {
      const f = state === "recording" ? api.live() : null;
      const mic = samples === 0 ? "wait" : f && (f.code === "no_audio" || f.code === "not_reaching") ? "fail" : maxLevel > 0 ? "ok" : "wait";
      const speech = heard ? "ok" : f && f.code === "too_quiet" ? "fail" : "wait";
      const tr = transcribing ? "ok" : words ? "ok" : "wait";
      const transcript = words ? "ok" : "wait";
      return { mic, speech, transcribing: tr, transcript, failure: f };
    },
  };
  api.reset();
  return api;
}
