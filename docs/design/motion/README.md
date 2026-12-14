# IO motion themes

Six motion languages for IO, all on the same mock screen. Each one uses the real
tokens, the real fonts and the real Nexus (`components/blackhole.js`).

- **Demo:** `frontend/lab/motion.html`. After merge it's at
  `http://localhost:8765/app/lab/motion.html` in IO. Before that, serve
  `frontend/` (`python3 -m http.server 8777 -d frontend`) and open
  `/lab/motion.html?theme=orbit`. Arrow keys switch theme; 1–4 views,
  Q–T states, A panel, S tasks, L list, P tour. Reduced motion and
  slow ×4 are toggles.
- **Orbit vs Kinetic, driven together:** `frontend/lab/compare.html` (one control bar, both screens).
- **Frames without clicking:** `docs/design/motion/index.html` (screenshots
  from Qt WebEngine).
- **Research:** `docs/superpowers/specs/2026-12-13-motion-themes-research.md`.
- **Code:** `frontend/lab/motion/kit.js` (shared helpers: reduced motion,
  springs, stagger, FLIP, frame timing), `stage.js` (the mock and its state),
  and one `<theme>.js` + `<theme>.css` per theme. Those files lift into
  the app as-is.

## Nexus is a hole now, not a picture

Before, Nexus rendered on an opaque black canvas, so anything that moved
into it vanished at a rectangle's edge. The lab now uses `blackhole.js`'s
existing `transparent` mode (alpha follows brightness: only the disk adds
light) and puts a black **event horizon** disc (`#nexus .horizon`) under the
canvas. Content now passes *behind* the glowing disk, faintly visible through
it, and disappears into the black core. There is no rectangle. Measured cost:
the same 60 fps (see Perf). **This should go into the app whatever theme is
picked.**

## The themes

| Theme | Feel | View change | State change (around Nexus) | Perf cost |
|---|---|---|---|---|
| **Orbit** | gravitational, physical, a little playful | content spirals into Nexus's core, Nexus arcs to its new slot, the new view is flung out of the core on a spring | orbit rings in the disk's own plane; faster and more of them as IO works, sized by your voice while listening; a shockwave on each change; the surround leans toward Nexus | low: transform/opacity only; but the longest view change (~1.5 s) |
| **Liquid** | soft, continuous, "one surface" | View Transitions API: Nexus, the ask bar → composer and the titles morph; the rest crossfades with a swell | the status pill reshapes to the new word; a slow plasma blob changes hue | low to medium: one VT snapshot per change; 4 single dropped frames (33 ms), at the snapshot of a view or state change |
| **Depth** | cinematic, spatial | the camera flies through the old view into the new one (direction-aware) | focus pull: the world recedes and dims while Nexus listens or works; sonar rings while researching | low: scale + opacity, no animated blur |
| **Instrument** | precise, fast, technical | a scan line wipes the new view in; Nexus snaps over in 220 ms; labels unscramble | corner brackets lock on; a tick ring steps; a radar sweep while researching | low: clip-path wipes repaint small layers; the shortest transitions |
| **Breath** | calm, ambient, quiet | overlapping 0.7 s dissolve; Nexus glides | a glow behind Nexus breathes at a rate set by the state; the surround dims | lowest: opacity only |
| **Kinetic type** | editorial, characterful | rows rise; the title cascades letter by letter with a weight fall | the status word waves in weight while IO thinks, swells with your voice while listening; the clock's weight follows the state | low to medium: weight animation re-lays out short labels each frame (never paragraphs); 2 single dropped frames, at the first view change and the first wave |

**Orbit** (spring k210/c21 ≈ 650 ms to settle, ~4% overshoot on transform
only; exits are 340 ms emphasized-accelerate). This is the most literal
reading of "Nexus at the centre". It's also the only theme where the black
hole *does* something to the interface, which the transparent Nexus and
horizon now make convincing. The risk is that it gets repetitive: a full
spiral on every view change is a lot. In the app I'd keep it for
home ⇄ other views and use a shorter pull between non-home views.

**Liquid** (spring k190/c20 on every shared element). The best single
"wow" moment is the ask bar becoming the composer as Nexus flies to the
header. It depends on the View Transitions API, which input-blocks for
~0.7 s and snapshots the page; fine in Chromium 140.

**Depth** (520 ms expo-out enter, 300 ms accelerate exit). Strong sense of
place, and its focus pull (the world recedes while you speak) is the clearest
"IO is listening to you" signal of the six. Pointer parallax on home is
subtle.

**Instrument** (cubic-bezier(.2,0,0,1), 120–260 ms, never overshoots). Feels
fastest and most "tool"; also the coldest, and it fights Nexus's organic look.

**Breath** (sine, 0.4–1.2 s). Nothing moves through space; it's almost its own
reduced-motion version. Calm, but view changes can feel slow and vague.

**Kinetic type** (expo-out; weight 820 → rest). Gets the most personality out
of Unbounded's weight axis, which is IO's display face. The waving status word
is a thinking indicator that is also readable text.

## Reduced motion

Every theme honours `prefers-reduced-motion`, and the demo has a toggle for
it. All spatial movement becomes ≤150 ms crossfades (enforced centrally in
`kit.anim`), loops stop, Nexus renders a still, and state stays readable
through the text label (`aria-live`). Liquid skips the View Transitions API
entirely. Checked: every trigger in every theme runs with no errors in
reduced mode.

## Perf (Qt WebEngine 6.140 / Chromium 140, Iris Xe, Wayland, 1400×900)

`scripts/motion_lab_capture.py --perf` runs all 17 triggers per theme at real
speed in a visible Qt WebEngine window (IO's engine) and records every rAF
delta. Raw data: `frame-timing.json`. Jank = a frame over 25 ms.

| Theme | View change (ms, avg) | Panel open / close (ms) | List (ms) | Avg fps | Worst frame | Janky frames / all |
|---|---|---|---|---|---|---|
| Orbit | 1548 | 666 / 297 | 941 | 60 | 17 ms | 0 / 1264 |
| Liquid | 773 | 763 / 764 | 978 | 60 | 33 ms | 4 / 1153 |
| Depth | 887 | 812 / 540 | 837 | 60 | 17 ms | 0 / 902 |
| Instrument | 546 | 435 / 224 | 400 | 60 | 17 ms | 0 / 771 |
| Breath | 964 | 674 / 502 | 1158 | 60 | 17 ms | 0 / 931 |
| Kinetic type | 1174 | 792 / 321 | 726 | 60 | 33 ms | 2 / 1186 |

Nexus runs throughout (transparent, 30 fps cap, its own governor). Every theme
holds 60 fps. The only frames over 25 ms are single 33 ms frames: Liquid's View
Transition snapshots (main-thread capture) and Kinetic's first weight layout of
a new word. Nobody notices one dropped frame at the start of a change, but
they're the measurable cost of those two techniques. Durations include a 60 ms
tail; state changes include a 0.9 s tail to cover the CSS transitions. One
multi-theme capture run hit a single Qt GPU-process hiccup
(`SharedImageManager … non-existent mailbox`) and stalled; rerun per theme, it
didn't recur.

## Deterministic first: state comes from the app, not the model

IO's rule (`.claude/rules/llm-boundaries.md`, "Deterministic first"):
motion state is driven by deterministic app state, never by a model. In the
app, the theme's `mode()` is called from the existing turn stages
(`progress.personaMode`: standby → listening → thinking → researching →
speaking). Nothing in any theme asks the model anything. How each theme keeps
fast, deterministic replies feeling instant:

- **Don't show a state that didn't happen.** If a reply resolves before the
  thinking state's first frame would matter (≲150 ms, e.g. a deterministic
  lookup), go straight to *speaking*. Every theme's state change is
  interruptible (Orbit's shockwave, Kinetic's cascade and Instrument's decode
  all just restart), so skipping a state costs nothing.
- **No minimum durations.** No theme holds a "thinking" animation for a fixed
  time; loops stop the moment the stage changes.
- **The reply enters with the list motion** (the same `list()` entrance as any
  item), so a fast answer appears with the theme's own arrival rather than
  after one. In Orbit it's flung out of Nexus; in Kinetic it rises.
- Instrument and Kinetic are the best at making speed *visible*: snappy
  220 ms changes, and a decode or cascade that finishes as the text lands.

## Decision (user, 2026-12-13): Kinetic type

The user compared Orbit and Kinetic side by side (`frontend/lab/compare.html`)
and chose **Kinetic type**, with two requirements, both now met in the lab:

1. **Nexus never overlaps text.** Every view has its own Nexus place
   (`.nexus-slot`): home is the hero, left of the clock with the status word
   under it; conversation, library and memory share one compact size
   (120×48) at the start of their header row, beside the title. A view without a
   slot hides Nexus instead of leaving it over content. On a view change the
   old rows lift out first, Nexus flies over an empty screen (480 ms
   expo-out), and the new rows rise only after it lands (330 ms in).
2. **Placements are distinct.** No text box intersects Nexus's box or its
   status label, checked by script in every view × every state (listening,
   thinking, researching, speaking, standby) and on every frame of 12 view
   flights between all view pairs. Result below.

**Result (2026-12-13, Kinetic type):** 20 view × state combinations and 12 view
flights (every pair of views, both directions), plus the Account panel opening
and closing in each: **0 overlaps** between Nexus or its status label and any
visible text (opacity ≥ 0.08). Before the fix, Library and Memory had no Nexus
place, so it stayed at the conversation header's position over their titles.

What carries over from Orbit: nothing in the motion. The transparent Nexus and
event-horizon disc stay app-wide.

## Applied to the app (2026-12-13)

`frontend/motion.js` + `frontend/motion.css`, wired into `app.js route()`,
`components/settings.js`, `components/composer.js` (status word),
`views/standby.js` and `views/conversation.js` (`#win[data-persona]` from turn
stages and mic events). Nexus is transparent with the horizon disc on both hosts.

The app differs from the lab in one way: views re-mount on navigation and each
has its own Nexus, so **Nexus doesn't fly**. It fades in its own place first
(home: centre above the clock; conversation: the 72×32 header slot beside the
title), and the text rises after it. Library and Memory have no Nexus, so it
never sits over their titles. Overlap check in the real app (every frame of 6
view changes, 1024×768): **0 overlaps**.

Frame timing in Qt WebEngine 6.140 (IO's engine), 1400×900, iGPU. Baseline is
the old CSS fade-stagger on the same views (`baseline-frame-timing.json`); with
Kinetic it is `app-frame-timing.json`:

| | baseline fps / worst | Kinetic fps / worst |
|---|---|---|
| view → conversation | 59 / 33 ms | 58 / 67 ms |
| view → library | 60 / 17 | 61 / 17 |
| view → records | 61 / 17 | 61 / 17 |
| view → standby | 59 / 33 | 59 / 67 |
| Account panel open | 59 / 50 | 59 / 67 |
| Account panel close | 62 / 17 | 61 / 17 |
| status word (thinking) | 60 / 33 | 60 / 17 |

Each run has at most one long frame, at the mount: that frame is spent building
the view and starting Nexus's WebGL context, which the baseline does too. The
motion itself runs at 60 fps.

## Earlier recommendation (before the decision)

**Orbit for space, Kinetic type for words, together, with the transparent
Nexus and horizon.** The user liked both, and they don't overlap: Orbit owns
where things go (views, panels, lists fall into and out of Nexus), and Kinetic
owns how text behaves (the status word, titles, the clock's weight). Merged,
IO has one strong idea (everything orbits the black hole) and one strong voice
(the type), and both are cheap on the iGPU. Specifically:

1. Orbit's `view`, `surface` and `list`; Orbit's rings for state.
2. Kinetic's state label (wave while thinking, voice-weight while
   listening), title cascade on view entry, clock weight by state; drop
   Orbit's status text styling.
3. Shorten Orbit's view change from ~1.5 s to ~900 ms total by pulling only tiers 3–4
   into the hole and crossfading the rest.
4. Ship `transparent: true` + the horizon disc for Nexus app-wide.

If only one theme can be picked as-is: **Orbit**.
