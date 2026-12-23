"""frontend/voicediag.js: which step of the voice path is failing, from plain numbers."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def run(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = f"""
      import {{ createDiag }} from {json.dumps((FRONTEND / 'voicediag.js').as_uri())};
      let now = 0; const d = createDiag(() => now);
      {body}
    """
    r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_a_flat_mic_is_reported_dead_after_a_beat_not_before():
    got = run("""
      for (now = 0; now < 1000; now += 20) d.sample(0);
      const early = d.live();
      for (; now <= 1500; now += 20) d.sample(0);
      console.log(JSON.stringify({ early, late: d.live(), steps: d.steps("recording") }));
    """)
    assert got["early"] is None
    assert got["late"]["code"] == "no_audio"
    assert got["steps"]["mic"] == "fail"


def test_a_working_mic_with_quiet_audio_is_too_quiet_only_after_three_seconds():
    got = run("""
      for (now = 0; now < 2500; now += 20) d.sample(0.01);
      const early = d.live();
      for (; now <= 3200; now += 20) d.sample(0.01);
      console.log(JSON.stringify({ early, late: d.live(), mic: d.steps("recording").mic }));
    """)
    assert got["early"] is None and got["late"]["code"] == "too_quiet" and got["mic"] == "ok"


def test_loud_audio_is_speech_and_words_clear_the_quiet_warning():
    got = run("""
      for (now = 0; now < 3500; now += 20) d.sample(0.01);
      d.text("hello");
      console.log(JSON.stringify({ live: d.live(), s: d.steps("recording") }));
    """)
    assert got["live"] is None and got["s"]["transcript"] == "ok" and got["s"]["speech"] == "ok"


def test_audio_that_never_reaches_the_service_is_called_out():
    got = run("""
      d.server(0);
      for (now = 0; now < 3000; now += 20) d.sample(0.3);
      console.log(JSON.stringify(d.live()));
    """)
    assert got["code"] == "not_reaching"


def test_verdicts_name_the_failing_step():
    got = run("""
      for (now = 0; now < 2000; now += 20) d.sample(0.4);        // speech, mic fine
      const empty = d.verdict({ transcript: "", stats: { verdict: "ok", speech_ratio: 0.5 } });
      const failed = d.verdict({ transcript: "", error: "model exploded" });
      const ok = d.verdict({ transcript: "hi" });
      const d2 = createDiag(() => now); now = 0; d2.reset(); for (; now < 2000; now += 20) d2.sample(0);
      const dead = d2.verdict({ transcript: "", stats: { verdict: "no_audio" } });
      const q = d2.verdict({ transcript: "", stats: { verdict: "too_quiet" } });
      console.log(JSON.stringify({ empty: empty.code, failed, ok, dead: dead.code, q: q.code }));
    """)
    assert got["empty"] == "empty"
    assert got["failed"] == {"code": "failed", "text": "Transcription failed: model exploded"}
    assert got["ok"] is None and got["dead"] == "no_audio" and got["q"] == "no_audio"  # dead mic wins over a stats guess


def test_nothing_said_and_nothing_wrong_has_no_failure():
    got = run("""
      for (now = 0; now < 2000; now += 20) d.sample(0.05);
      console.log(JSON.stringify(d.verdict({ transcript: "", stats: { verdict: "ok", speech_ratio: 0 } })));
    """)
    assert got is None
