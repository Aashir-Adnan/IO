"""Voice input controller (frontend/voiceinput.js): live words land in the ask
box, Stop keeps them for the user to send, Send/Cancel, silence auto-stop.
Driven in node with a fake input, a fake mic and a fake clock (no DB, no mic)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"

PRELUDE = f"""
import {{ createVoiceInput }} from {json.dumps((FRONTEND / 'voiceinput.js').as_uri())};
let now = 0;
const input = {{ value: "", placeholder: "Ask IO anything", readOnly: false,
  events: [], dispatchEvent(e) {{ this.events.push(e.type); return true; }}, focus() {{}} }};
globalThis.Event = class {{ constructor(t) {{ this.type = t; }} }};
const subs = [];
let micLevel = 0, micText = null, micFinal = "", started = 0, stopped = 0;
const mkMic = ({{ onText }}) => {{
  micText = onText;
  return {{
    start: async () => {{ started++; }},
    stop: async () => {{ stopped++; return {{ transcript: micFinal }}; }},
    level: () => micLevel,
    streaming: true,
  }};
}};
let submitted = [];
const states = [];
function make(opts = {{}}) {{
  return createVoiceInput({{
    input, createMic: mkMic, clock: () => now,
    submit: (t) => submitted.push(t),
    onState: (s) => states.push(s),
    silenceMs: 2500, noSpeechMs: 8000, autoSend: false, ...opts,
  }});
}}
"""


def run(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    r = subprocess.run([node, "--input-type=module", "-e", PRELUDE + body],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_interim_words_land_in_the_input():
    got = run("""
      const v = make(); await v.start();
      micText("hello"); const a = input.value;
      micText("hello there"); const b = input.value;
      console.log(JSON.stringify({ a, b, ro: input.readOnly, ev: input.events.includes("input") }));
    """)
    assert got["a"] == "hello" and got["b"] == "hello there"
    assert got["ro"] is True and got["ev"] is True


def test_stop_keeps_text_and_does_not_submit():
    got = run("""
      micFinal = "hello there world";
      const v = make(); await v.start();
      micText("hello there");
      await v.stop();
      console.log(JSON.stringify({ val: input.value, sub: submitted, ro: input.readOnly, st: v.state }));
    """)
    assert got == {"val": "hello there world", "sub": [], "ro": False, "st": "idle"}


def test_send_submits_once():
    got = run("""
      micFinal = "buy milk";
      const v = make(); await v.start();
      micText("buy");
      await Promise.all([v.send(), v.send()]);
      console.log(JSON.stringify({ sub: submitted, val: input.value }));
    """)
    assert got["sub"] == ["buy milk"]


def test_cancel_clears_and_submits_nothing():
    got = run("""
      input.value = "";
      const v = make(); await v.start();
      micText("oops wrong");
      await v.cancel();
      micText("late words");           // a straggling callback after cancel
      console.log(JSON.stringify({ val: input.value, sub: submitted, st: v.state, ro: input.readOnly }));
    """)
    assert got == {"val": "", "sub": [], "st": "idle", "ro": False}


def test_second_recording_appends_to_the_box():
    got = run("""
      micFinal = "first part";
      const v = make(); await v.start(); micText("first part"); await v.stop();
      micFinal = "second part";
      await v.start(); micText("second");
      const live = input.value;
      await v.stop();
      console.log(JSON.stringify({ live, val: input.value }));
    """)
    assert got["live"] == "first part second"
    assert got["val"] == "first part second part"


def test_cancel_keeps_text_typed_before_recording():
    got = run("""
      input.value = "remind me to";
      const v = make(); await v.start(); micText("call mum"); await v.cancel();
      console.log(JSON.stringify({ val: input.value }));
    """)
    assert got["val"] == "remind me to"


def test_silence_stops_only_after_speech():
    got = run("""
      micFinal = "hi there";
      const v = make(); await v.start();
      // quiet for 5 s with no speech yet: must NOT stop (no-speech limit is 8 s)
      for (now = 0; now <= 5000; now += 100) await v.tick();
      const before = v.state;
      // speech, then silence
      micLevel = 0.5; for (; now <= 6000; now += 100) await v.tick();
      micText("hi there");
      micLevel = 0.0;
      let at = null;
      for (; now <= 12000; now += 100) { await v.tick(); if (v.state === "idle") { at = now; break; } }
      console.log(JSON.stringify({ before, at, val: input.value, sub: submitted }));
    """)
    assert got["before"] == "recording"
    assert 8400 <= got["at"] <= 8700          # last voice ~6000 + 2500
    assert got["val"] == "hi there" and got["sub"] == []


def test_no_speech_for_a_long_while_stops_with_notice():
    got = run("""
      micLevel = 0.03;                     // a live mic, just nobody talking
      const v = make(); await v.start();
      for (now = 0; now <= 9000; now += 100) await v.tick();
      console.log(JSON.stringify({ st: v.state, last: states[states.length - 1], val: input.value }));
    """)
    assert got["st"] == "idle"
    assert got["last"]["notice"] == "Didn't catch anything."
    assert got["val"] == ""


def test_silence_zero_disables_auto_stop():
    got = run("""
      const v = make({ silenceMs: 0 }); await v.start();
      micLevel = 0.5; for (; now <= 1000; now += 100) await v.tick();
      micLevel = 0; micText("x");
      for (; now <= 60000; now += 100) await v.tick();
      console.log(JSON.stringify({ st: v.state }));
    """)
    assert got["st"] == "recording"


def test_batch_mode_shows_listening_placeholder_then_fills_after_stop():
    got = run("""
      micFinal = "batch words";
      const v = createVoiceInput({ input, clock: () => now, submit() {}, onState() {},
        createMic: (o) => ({ start: async () => {}, stop: async () => ({ transcript: micFinal }), level: () => 0, streaming: false }),
        silenceMs: 2500, noSpeechMs: 8000 });
      await v.start(); const ph = input.placeholder, live = input.value;
      await v.stop();
      console.log(JSON.stringify({ ph, live, after: input.value, ph2: input.placeholder }));
    """)
    assert got == {"ph": "Listening…", "live": "", "after": "batch words", "ph2": "Ask IO anything"}


def test_wake_recording_sends_itself_after_the_silence_stop_but_a_manual_one_does_not():
    got = run("""
      micFinal = "pull up my work folder";
      const w = make(); await w.start({ autoSend: true });
      micText("pull up my work folder"); micLevel = 0.5; await w.tick();
      micLevel = 0; now += 2600; await w.tick();
      const a = [...submitted];
      submitted.length = 0; input.value = "";
      const m = make(); await m.start();
      micText("hello"); micLevel = 0.5; await m.tick();
      micLevel = 0; now += 2600; await m.tick();
      console.log(JSON.stringify({ a, b: submitted }));
    """)
    assert got == {"a": ["pull up my work folder"], "b": []}


def test_silence_after_speech_sends_by_itself_when_auto_send_is_on():
    got = run("""
      micFinal = "buy milk";
      const v = make({ autoSend: true }); await v.start();
      micLevel = 0.5; for (; now <= 1000; now += 100) await v.tick();
      micText("buy milk"); micLevel = 0;
      for (; now <= 6000; now += 100) await v.tick();
      console.log(JSON.stringify({ sub: submitted, st: v.state, last: states[states.length - 1].state }));
    """)
    assert got == {"sub": ["buy milk"], "st": "idle", "last": "sent"}


def test_manual_stop_is_an_override_and_never_sends():
    got = run("""
      micFinal = "buy milk";
      const v = make({ autoSend: true }); await v.start(); micText("buy milk");
      await v.stop();
      micLevel = 0; for (; now <= 9000; now += 100) await v.tick();
      console.log(JSON.stringify({ sub: submitted, val: input.value }));
    """)
    assert got == {"sub": [], "val": "buy milk"}


def test_nothing_heard_never_sends_even_with_auto_send():
    got = run("""
      const v = make({ autoSend: true }); await v.start();
      for (now = 0; now <= 9000; now += 100) await v.tick();
      console.log(JSON.stringify({ sub: submitted }));
    """)
    assert got["sub"] == []


def test_states_say_listening_then_hearing_then_processing():
    got = run("""
      micFinal = "hi";
      const v = make({ autoSend: true }); await v.start();
      const a = states[states.length - 1];
      micLevel = 0.5; await v.tick(); const b = states[states.length - 1];
      micLevel = 0; for (now = 100; now <= 4000; now += 100) await v.tick();
      console.log(JSON.stringify({ a: [a.state, a.hearing], b: [b.state, b.hearing],
        seq: states.map((s) => s.state).filter((x, i, arr) => x !== arr[i - 1]) }));
    """)
    assert got["a"] == ["recording", False] and got["b"] == ["recording", True]
    assert got["seq"] == ["starting", "recording", "transcribing", "idle", "sent"]


def test_repeated_identical_partials_do_not_hold_the_silence_open():
    got = run("""
      micFinal = "hello there";
      const v = make({ autoSend: true }); await v.start();
      micLevel = 0.5; for (; now <= 1000; now += 100) await v.tick();
      micLevel = 0;
      for (; now <= 6000; now += 100) { micText("hello there"); await v.tick(); }   // the server re-polls the pause
      console.log(JSON.stringify({ sub: submitted }));
    """)
    assert got["sub"] == ["hello there"]


def test_a_dead_mic_says_so_instead_of_didnt_catch_anything():
    got = run("""
      const v = make({ autoSend: true }); await v.start();
      for (now = 0; now <= 9000; now += 100) await v.tick();
      const last = states[states.length - 1];
      console.log(JSON.stringify({ n: last.notice, code: last.failure && last.failure.code, sub: submitted }));
    """)
    assert got == {"n": "No audio from the microphone.", "code": "no_audio", "sub": []}


def test_the_page_hears_about_a_start_at_once_and_the_steps_follow_the_audio():
    got = run("""
      const v = make(); const p = v.start();
      const first = states[0].state;               // before the mic has opened
      await p; micLevel = 0.4; await v.tick(); micText("hello");
      const s = states[states.length - 1].steps;
      console.log(JSON.stringify({ first, mic: s.mic, speech: s.speech, tr: s.transcript }));
    """)
    assert got == {"first": "starting", "mic": "ok", "speech": "ok", "tr": "ok"}


def test_an_empty_result_from_a_working_mic_blames_transcription():
    got = run("""
      micFinal = "";
      const v = make(); await v.start();
      micLevel = 0.5; for (; now <= 1500; now += 100) await v.tick();
      await v.stop();
      console.log(JSON.stringify(states[states.length - 1].failure));
    """)
    assert got["code"] == "empty" and "transcription returned nothing" in got["text"]


def test_a_service_error_is_shown_with_its_reason():
    got = run("""
      const v = createVoiceInput({ input, clock: () => now, submit() {}, onState: (s) => states.push(s),
        createMic: () => ({ start: async () => {}, stop: async () => ({ transcript: "", error: "model exploded" }), level: () => 0.4, streaming: true }),
        silenceMs: 2500, noSpeechMs: 8000, autoSend: false });
      await v.start(); for (; now <= 600; now += 100) await v.tick(); await v.stop();
      console.log(JSON.stringify(states[states.length - 1].failure));
    """)
    assert got["text"] == "Transcription failed: model exploded"


def test_a_second_start_while_the_mic_is_opening_is_ignored():
    got = run("""
      let opened = 0;
      const slow = () => ({ start: () => new Promise((r) => setTimeout(() => { opened++; r(); }, 30)),
        stop: async () => ({ transcript: "" }), level: () => 0, streaming: true });
      const v = createVoiceInput({ input, clock: () => now, submit() {}, onState() {}, createMic: slow });
      const a = v.start(), b = v.start();
      console.log(JSON.stringify({ a: await a, b: await b, opened }));
    """)
    assert got == {"a": True, "b": False, "opened": 1}


def test_after_a_failure_the_strip_marks_the_step_that_failed():
    got = run("""
      const v = make(); await v.start();
      for (now = 0; now <= 9000; now += 100) await v.tick();      // dead mic
      const dead = states[states.length - 1].steps;
      micFinal = ""; micLevel = 0.5;
      const v2 = make(); await v2.start(); for (let i = 0; i < 15; i++) { now += 100; await v2.tick(); } await v2.stop();
      const empty = states[states.length - 1].steps;
      console.log(JSON.stringify({ dead: [dead.mic, dead.transcribing], empty: [empty.mic, empty.speech, empty.transcribing] }));
    """)
    assert got == {"dead": ["fail", "wait"], "empty": ["ok", "ok", "fail"]}
