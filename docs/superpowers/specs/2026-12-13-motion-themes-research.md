# Motion and transitions for IO: research notes (2026-12-13)

These notes back the motion-theme demo (`frontend/lab/motion.html`, summary in
`docs/design/motion/README.md`). The target is IO's desktop window: pywebview
on **Qt WebEngine 6.140 = Chromium 140.0.7339** (checked with
`qWebEngineChromiumVersion()` in IO's venv), on an Intel Iris Xe iGPU, with
Nexus (a WebGL2 ray-marcher, about 5% of the iGPU) always on screen. Every
technique below is judged on two questions: what does it cost next to Nexus,
and what does it become under `prefers-reduced-motion`.

## 1. What runs cheaply in Chromium 140

| Property animated | Where it runs | Cost on Iris Xe next to Nexus |
|---|---|---|
| `transform`, `opacity` (CSS animation/transition or WAAPI `el.animate`) | compositor thread, no layout or paint | negligible; stays smooth even when the main thread is busy |
| `clip-path` (inset/circle) | repaints the clipped layer every frame (not reliably composited) | low for small or medium layers; watch it on full-window wipes |
| `filter: blur()` on an element | GPU, but each frame re-blurs the layer | medium to high; scales with radius × area |
| `backdrop-filter: blur()` that changes, or sits over moving content (Nexus!) | re-blurs the backdrop every frame | **highest**; animated blur is a known iGPU hog ([Chrome: animated blur](https://developer.chrome.com/blog/animated-blur), [Mozilla 1732817](https://bugzilla.mozilla.org/show_bug.cgi?id=1732817)) |
| `font-variation-settings` / `font-weight` | layout and paint of that text each frame | low for a short label, bad for paragraphs |
| width, height, top, left | layout every frame | avoid: use FLIP instead (measure, invert with a transform, play) |

Rule for IO: **move things with transform and opacity; reserve clip-path for
reveals of bounded panels; never animate blur over Nexus.** A static blur
(set once, not animated) is fine.

## 2. View and route transitions

- **The View Transitions API** (same-document `document.startViewTransition`)
  has been in Chromium since 111. Chromium 140 has everything relevant:
  `view-transition-class` and transition *types* (2024), and **nested view
  transition groups, first shipped in Chrome 140**. Nesting brings back
  clipping and 3D inside a transition
  ([Chrome: nested groups](https://developer.chrome.com/docs/css-ui/view-transitions/nested-view-transition-groups),
  [What's new in view transitions, 2025](https://developer.chrome.com/blog/view-transitions-in-2025)).
  So IO's window gets the full API with no polyfill.
- What it does: the browser snapshots the old state, you mutate the DOM
  synchronously, and the browser cross-fades and morphs every element that
  has the same `view-transition-name` on both sides. That is a real
  **shared-element morph**: the ask bar becomes the composer, and Nexus flies
  from the home centre into the conversation header.
- Cost: one GPU texture per named element plus the root, animated with
  transform and opacity. It is cheap, but the snapshot is taken on the main
  thread, so keep named elements to roughly 10. The old view is a static
  bitmap during the transition. The new view is live, so Nexus keeps
  rendering.
- Caveat: input is blocked while a transition runs. Keep it at or under
  ~450 ms and call `skipTransition()` if a new one starts.
- The alternative, already used by IO today, is per-element WAAPI with FLIP,
  in tiers (structure, content, controls, detail). It is just as cheap, gives
  finer control and is interruptible. Its drawback is more code per morph.

## 3. Easing: curves vs springs

- **Enter decelerates, exit accelerates, and exits are shorter.** Material 3
  calls these the emphasized pair: decelerate `cubic-bezier(.05,.7,.1,1)` for
  incoming, accelerate `cubic-bezier(.3,0,.8,.15)` for outgoing, with
  durations from 50 ms (micro) to about 500 ms (large spatial)
  ([M3 tokens, via motion-token guide](https://camoa.github.io/dev-guides/css/css-craft/motion-design-tokens),
  [Material duration & easing](https://m1.material.io/motion/duration-easing.html)).
- **Springs** feel physical: they overshoot and settle, and they can pick up
  the current velocity when interrupted. CSS can now express a precomputed
  spring as `linear()` with many stops, running on the compositor like any
  other easing
  ([Chrome: linear()](https://developer.chrome.com/docs/css-ui/css-linear-easing-function),
  [Chrome: physics-based easing](https://developer.chrome.com/docs/modern-web-guidance/guides/ui-behaviors/physics-based-easing),
  [Josh Comeau on linear()](https://joshwcomeau.com/animation/linear-timing-function)).
  Never put an overshooting curve on `opacity`: values past 0 or 1 flicker.
  The demo generates `linear()` springs in JS (`motion/kit.js: spring()`) and
  uses them only on transform.
- **Durations used in the demo:** micro-interactions 90–160 ms; panels
  220–420 ms; view changes 260–600 ms; ambient loops 2–6 s.

## 4. Choreography and stagger

- Stagger in **tiers, not per item**: structure, then primary content, then
  controls, then detail. IO's `app.css` already does this, with steps of
  0/70/140/210 ms.
- Per-item list stagger: 20–60 ms between items, **capped** (for example the
  first 8 items, then the rest together) so a long list never takes over
  ~400 ms.
- Exit before enter, and make the exit about half as long as the enter.
- One focal motion at a time: during a view change Nexus moves *or* the
  content moves prominently, not both at full amplitude.

## 5. Micro-interactions

- Press: scale 0.96–0.98 in ≤100 ms, release on a spring or ease-out.
- Toggle: the knob travels on the theme's easing, and the track colour
  crossfades. Under reduced motion it changes state only.
- Focus rings appear instantly; they are never animated.

## 6. Loading and thinking indicators, and the persona

- Voice assistants converge on four states with distinct motion vocabularies:
  idle is a soft pulse; listening expands and reacts to the voice level;
  thinking has rotational or inner motion; speaking swells and follows speech
  ([Rive orb state machine](https://dev.to/uianimation/building-a-smart-orb-animation-for-ai-assistants-in-rive-3off),
  [Stream voice visuals](https://getstream.io/chat/docs/sdk/flutter/ai-components/voice-visualizations/),
  [Gemini motion patterns](https://docs.partner.android.com/drivingux/gemini/voice-plate/motion-patterns)).
  Google's Gemini illustration guidance: *inner* motion communicates
  thinking and analysis
  ([design.google](https://design.google/library/gemini-ai-visual-design)).
- IO already has this inside Nexus (colour and spin per state). The themes
  decide how the **UI around** Nexus reacts: rings, a label, the level meter,
  and how much the rest of the screen recedes.
- **State must not be motion-only.** Every theme keeps a text label ("Listening",
  "Thinking", …) in an `aria-live="polite"` region; the animation is a second
  channel, never the only one
  ([Stream RN accessibility note](https://getstream.io/chat/docs/sdk/react-native/ui-cookbooks/ai/voice-agent-visuals/)).
- Indicators loop, so they need a calm period (≥1.2 s) and must stop when the
  state ends. Under reduced motion they become a static glyph plus the label.

## 7. Reduced motion

- WCAG 2.3.3 *Animation from Interactions* (AAA) asks that motion triggered by
  interaction can be turned off unless it is essential, and lists
  `prefers-reduced-motion` (C39 for CSS, SCR40 for JS) as a sufficient technique
  ([W3C Understanding 2.3.3](https://w3.org/WAI/WCAG21/Understanding/animation-from-interactions)).
- **Replace motion with a crossfade; don't remove the feedback entirely.**
  Spatial movement, scaling, parallax and zoom are the triggers
  ([web.dev: motion](https://web.dev/learn/accessibility/motion),
  [Smashing: reduced motion](https://www.smashingmagazine.com/2020/09/design-reduced-motion-sensitivities)).
  Opacity changes of ≤150 ms are safe.
- Loops longer than 5 s should be pausable. Nexus already renders a still
  frame under reduced motion (`blackhole.js`).
- The JS must honour it too. The demo routes every WAAPI call through
  `motion/kit.js`, which turns transforms into short fades when reduced.

## 8. What this means for IO

1. Keep transform + opacity as the default vocabulary. Every theme in the
   demo stays inside it, except Instrument (clip-path wipes), Kinetic type
   (weight morphs on short labels) and Liquid (an SVG goo filter on one 40 px
   indicator).
2. Use the View Transitions API for the one morph that matters, Nexus and
   the ask bar moving between home and conversation. Chromium 140 supports
   it fully.
3. Use springs on transform only, as precomputed `linear()`.
4. Animate nothing blurred over Nexus. Depth/cinematic looks fake depth with
   scale + brightness + opacity rather than animated blur.
5. Under reduced motion every theme falls back to ≤150 ms crossfades, still
   Nexus and static indicators with live text labels.
