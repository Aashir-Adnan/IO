"""Opt-in (IO_VOICE_TESTS=1): Kokoro says a sentence with a hard name, Whisper
transcribes it back, with and without the names prompt. Reports name accuracy,
word error rate and decode time; asserts biasing never makes names worse.
Whisper size: IO_NAMES_WHISPER (default base), CPU int8 so the GPU stays cool."""
import os
import re
import time

import pytest

from io_assistant.config import VoiceConfig
from io_assistant.resolve.phonetic import Known, apply_hits, find_hits
from io_assistant.speak import engines
from io_assistant.speak.kokoro_assets import KokoroAssets

pytestmark = [pytest.mark.voice,
              pytest.mark.skipif(os.environ.get("IO_VOICE_TESTS") != "1", reason="opt-in")]

NAMES = ["Al Ameer", "Mehnaz", "Muhammad", "Aashir", "Siobhan", "Nguyen", "Xiaoming",
         "Oleksandr", "Priyanka", "Zeynep", "Saoirse", "Wojciech"]
PROMPT = f"Names: {', '.join(NAMES)}."


def _w(s):
    return re.findall(r"[a-z0-9']+", s.lower())


def _wer(ref, hyp):
    r, h = _w(ref), _w(hyp)
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
    return d[-1] / max(1, len(r))


def test_round_trip_with_and_without_biasing(tmp_path, capsys):
    from faster_whisper import WhisperModel

    kdir = os.environ.get("IO_KOKORO_DIR") or os.path.expanduser("~/.local/share/io/kokoro")
    if not KokoroAssets(kdir).ready():
        pytest.skip("Kokoro not downloaded")
    spk = engines.build_speaker(VoiceConfig(kokoro_dir=kdir), {})
    model = WhisperModel(os.environ.get("IO_NAMES_WHISPER", "base"), device="cpu", compute_type="int8")
    known = [Known("person", i, n) for i, n in enumerate(NAMES)]
    rows = {"plain": [0, 0.0, 0.0, 0], "biased": [0, 0.0, 0.0, 0], "plain+repair": [0, 0.0, 0.0, 0]}
    for name in NAMES:
        text = f"Remind me to call {name} tomorrow at five."
        f = tmp_path / "s.wav"
        f.write_bytes(spk.synthesize(text))
        for mode, prompt in (("plain", None), ("biased", PROMPT)):
            t0 = time.perf_counter()
            segs, _ = model.transcribe(str(f), language="en", beam_size=1, initial_prompt=prompt,
                                       condition_on_previous_text=False)
            heard = " ".join(s.text for s in segs).strip()
            dt = time.perf_counter() - t0
            for key, got in ((mode, heard),) + ((("plain+repair", apply_hits(heard, [
                    h for h in find_hits(heard, known) if h.action == "replace"])),) if mode == "plain" else ()):
                r = rows[key]
                r[0] += name.lower() in got.lower()
                r[1] += _wer(text, got)
                if key == mode:
                    r[2] += dt
                r[3] += 1
            print(f"{mode:7} {name:10} -> {heard}")
    with capsys.disabled():
        for k, (ok, wer, secs, n) in rows.items():
            print(f"{k:13} names right {ok}/{n}  mean WER {wer / n:.3f}  mean decode {secs / n:.2f}s")
    assert rows["biased"][0] >= rows["plain"][0]
