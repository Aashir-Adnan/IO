# IO hype video: theme, style and five storyboards

Brief: a short, hyped launch video for IO's first release. The vibe is
**space, black holes, knowledge and security**. It's for the README, the
release page and social posts, so it has to work with the sound off.

## Theme: "Nothing escapes"

A black hole is the one place in the universe where information goes in and
never comes back out. That's IO's promise about your data. The same black hole
is also where everything collects: your memories pile up like an accretion
disk, ordered and bright, and IO can answer from them. So the one image carries
both ideas: **gravity holds your knowledge together, and the event horizon keeps
it private.**

Taglines to pick from:
- **Nothing escapes.** (lead line)
- Everything you know. Nowhere else.
- Your memory has its own gravity.
- Runs on your machine. Stays on your machine.

## Style guide

| | |
|---|---|
| **Palette** | Void black `#000` for most of the frame. IO violet `#a78bfa` and deep violet `#3b0764` for light and glow. Ink `#ece9f5` for type. One hot accent, a white-gold `#ffd9a0`, only for the inner edge of the accretion disk and the single "lock" moment. Nothing else. |
| **Type** | Headlines in **Unbounded** (wide, cosmic), body and UI in **Inter**, data and terminal moments in **IBM Plex Mono**. These are the fonts IO already bundles, so the video and the app look like one thing. Headlines are all caps with wide tracking. |
| **Imagery** | IO's own ray-traced black hole (`frontend/components/blackhole.js`, variants nexus / gargantua / devourer), sparse star fields, real footage of the app (no mock-ups), and memories shown as small glowing text fragments. |
| **Motion** | Slow orbital drift, then a sudden pull. Ease-in-cubic as things fall in; light bends round the horizon (lensing); hard cuts on the beat. Every shot has one moving idea. No spinning logos, no lens flares. |
| **Sound** | A low drone that rises, sub-bass hits on the cuts, a rising synth swell into the title, then silence on "Nothing escapes." Generated for this video (no licensed music). The video still reads with the sound off. |
| **Format** | 1920×1080 at 30 fps, 30–45 s, H.264 MP4. Also a looping WebM/webp cut for the README and a 1280×640 frame for GitHub's social preview. |
| **Don't** | Stock "hacker" imagery, padlock clip-art, fake UI, claims IO can't back up (it's local-first, not "unhackable"). |

---

## 1. Event Horizon (recommended)

*The thesis in one shot: information falls in and never leaves.* About 40 s.

| Time | Picture | Text / sound |
|---|---|---|
| 0–4 s | Black screen. A few stars fade in. Far off, the violet black hole, small. | Low drone. |
| 4–10 s | Pieces of a day drift across the frame as small glowing text: "coffee with Maya", "renew car insurance Fri", "lease.pdf", "Mom's birthday". They start to bend toward the hole. | Drone rises. |
| 10–16 s | Push in. The fragments spiral into the accretion disk and become streaks of light. | Sub hit on each streak. |
| 16–20 s | Flash to black. | Silence, then **NOTHING ESCAPES.** in Unbounded. |
| 20–24 s | A data stream tries to leave the disk toward the edge of the frame and is bent back by the lensing. One line in Plex Mono: `outbound: 0 bytes`. | Low pulse. |
| 24–34 s | The disk resolves into IO's real home screen; cut to the real demo: "What's on my plate this week?" and the answer, ordered and bright. | Synth swell. |
| 34–40 s | The black hole again, centred. **IO**, then "Your memory. Your machine." and "v0.1 · Windows · Linux". | Final sub hit, ring out. |

## 2. Orbit

*Knowledge as a solar system with you at the centre.* About 35 s.

| Time | Picture | Text / sound |
|---|---|---|
| 0–6 s | A single point of light (you). Planets drift into orbit around it, labelled: Maya, Mom, Blue Bottle, the car. | Gentle pulsing pad. |
| 6–14 s | Moons form round the planets: "started at the library", "birthday Mar 3". Faint orbit lines connect them. | Bell tones per moon. |
| 14–20 s | A question launches as a probe: "Where does Maya work now?" It slingshots past two planets. | Whoosh, beat drops in. |
| 20–28 s | The probe returns and the answer lands in the real app: "Maya works at the city library." | Kick on the landing. |
| 28–35 s | Pull back: the whole system is inside a black hole's dark circle. **Everything you know. Nowhere else.** Then **IO**. | Swell, cut to silence. |

## 3. Signal Lost

*Security, told as a mission log of signals that never get out.* About 30 s.

| Time | Picture | Text / sound |
|---|---|---|
| 0–5 s | Mission-control monospace on black: `TRACKING OUTBOUND SIGNALS…` with a blinking cursor. | Radio static. |
| 5–12 s | A radar sweep. Each sweep lists a thing that isn't happening: `telemetry: none`, `analytics: none`, `cloud calls: off`. | A tick per line. |
| 12–18 s | A signal blip tries to leave the radar circle and curls back into the violet black hole at the centre. | Static cuts out. |
| 18–24 s | `SIGNAL LOST.` Then the real IO window fades up over the radar. | Deep hit. |
| 24–30 s | **Your data has its own gravity.** Then **IO**, "local-first assistant". | Ring out. |

## 4. Launch Sequence

*The release itself, told as a countdown.* About 35 s, the most hyped of the five.

| Time | Picture | Text / sound |
|---|---|---|
| 0–4 s | **T-10.** A launch checklist in Plex Mono, ticking: `python 3.12 ✓`, `database ✓`, `local model 2.5 GB ✓`, `voice ✓`. These are the real installer steps. | Fast ticking, building drums. |
| 4–12 s | The countdown with hard cuts between IO features: memory, to-do, files, voice, computer access. One word each, Unbounded, full frame. | Kick on every number. |
| 12–16 s | **T-0.** White flash. | Silence. |
| 16–26 s | Liftoff: the camera rushes through a star field into the black hole and out the other side into the real app. | Huge swell. |
| 26–35 s | **IO v0.1** · "Windows · Linux" · "Download on GitHub". | Final hit. |

## 5. Constellations

*Calm and poetic: your day becomes the night sky.* About 40 s.

| Time | Picture | Text / sound |
|---|---|---|
| 0–8 s | A slow night sky. Stars brighten one by one, each a small memory: "coffee", "Maya", "library", "Friday". | Soft piano-like synth. |
| 8–18 s | Lines draw between them into constellations: a person, a place, a week. | Notes resolve into a chord. |
| 18–26 s | A voice-like typed line: "What's on my plate this week?" The constellations light up in order. | Sparkle. |
| 26–34 s | The sky folds into the black hole; the real answer appears in the app. | Chord swells. |
| 34–40 s | **Everything you know. Nowhere else.** Then **IO**. | Fade. |

---

## How it will be made

All rendering is local and scripted: one HTML/canvas scene per shot, plus IO's
own WebGL black hole, rendered frame by frame on a virtual clock so every frame
is deterministic. The real app footage comes from the same recorder as
`docs/media/demo.webp`. The audio is synthesised with numpy, and ffmpeg muxes
the result to MP4/WebM. No stock assets, no licensed music.
