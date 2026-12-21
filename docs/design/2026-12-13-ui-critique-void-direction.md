# IO UI critique: moving to a near-black "black hole" look (2026-12-13)

Produced by a design-research subagent, read-only: all of `frontend/` was read,
the running app opened, views switched and nothing typed or submitted.
Companion to the idle-animation lab at `frontend/lab/blackholes.html`.

## 1. Inventory

| View | Route | Files |
|---|---|---|
| Home / standby | `standby` | `views/standby.js`, `components/orb.js`, `widgets/{board,layout,index}.js` |
| Widgets | (on home) | `widgets/todo.js`, `widgets/alerts.js`, `widgets/weather.js`, `widgets/timezones.js` + `tz.js` |
| Conversation | `conversation` | `views/conversation.js`, `components/{bubble,card,composer,history,inspector}.js`, `progress.js`, `typing.js` |
| Voice page | `talk` | `views/listening.js` |
| Library | `library` (`files`, `gallery`) | `views/library.js`, `components/lightbox.js` |
| Memory | `records` | `views/records.js` |
| Settings sheet | gear (sheet) | `components/settings.js` |
| Tasks mini-window | `#tasks` | `views/tasks.js`, `app.css:1270-1280` |

## 2. Per-page critique

**Global**
- Not dark enough, and blue-grey rather than purple: ground `#0d0e15`, window gradient `#1a1c29 → #121320` (`tokens.css:62-63, 101-104`). The new look needs a true void with purple used only as emitted light.
- Small-text contrast fails: `--ink-3 #6d7183` is 3.5-3.8:1 and is used on every 9-10px mono label; `.kicker.accent` (`--color-accent-700`) is 2.7:1 (`app.css:266`).
- Too many thin weights: body text is Inter 300 at 14.5-15px (`app.css:416, 456, 596`), which shimmers on near-black in Qt WebEngine. The clock asks for weight 200, which isn't shipped.
- The spacing scale (2.8px steps, `tokens.css:54-56`) is mostly unused; app.css hand-codes 7/9/11/13/14/17/22/26px.
- Surfaces have no depth on dark: cards are `rgba(255,255,255,.03)` with no edge (`.wcard`, `app.css:1186`).
- The light theme doubles the cost of every token change (`tokens.css:117-157`).
- The topbar status misleads: "OLLAMA · IDLE" is hardcoded (`conversation.js:20`), and standby shows "LOCAL · ENCRYPTED" when *disconnected* (`standby.js:33`).

**Home**
- Works: the two-row clock with tabular numerals.
- Three competing zones (clock, widgets, greeting plus ask bar). The greeting is a 15px caption wedged above the input.
- An orphaned `.hair` divider sits over an empty agenda (`standby.js:52`).
- Widgets are clipped at `max-height: 44vh` with hidden scrollbars (`app.css:1178-1180, 1267-1268`).
- Empty states waste space: an empty To-do card, and the Important card is mostly an upsell.
- The ask bar is overloaded: the 3 nav icons have no tooltips, and its 3% fill will vanish on a darker ground.
- Placeholder examples (`standby.js:17-27`) use specific names and read like real memory.

**Conversation**
- Works: the turn-pending strip (shimmer, timer, collapsible steps; `app.css:550-610`) and the streaming reveal.
- The empty state is one grey sentence (`conversation.js:89`).
- The history search is presentational only (`conversation.js:60-63`).
- The IO avatar is tiny (`app.css:625-633`).
- **There is no CSS** for `.file-row/.file-title/.file-path/.file-why` (`card.js:100-127`) or `.col-filter`, so they render unstyled.
- Sources are 9px mono `--ink-3` (`app.css:704-722`).
- The rail is barely separated from the main area.

**Voice page:** a separate full screen with debug telemetry. Its hint says "release Alt Space" even when opened by a click (`conversation.js:115`), and it uses the batch recorder, so there's no live transcript.

**Library:** the no-folder empty state is a 10px top-left hint. The back button is an unlabeled chat icon.

**Memory:** the empty state doesn't explain anything. Back goes to conversation but Esc goes to standby (`records.js:189,198`). Date editing uses `window.prompt()` (`records.js:267`).

**Settings:** the close button is a check-mark (`settings.js:91`), "Speak replies" is a native OS checkbox, headers are low contrast, there are no backend/widgets sections, and the sync copy is developer text.

**Tasks window:** sparse, with no quick-add field.

## 3. Reference board

- Gemini "Neural Expressive" (May 2026): a centred greeting, a floating pill input, and a gradient glow instead of spinners while it works. [Android Authority](https://www.androidauthority.com/gemini-neural-expressive-android-app-hands-on-3668985/), [Dezeen](https://www.dezeen.com/2026/05/19/google-rolls-out-neural-expressive-redesign-of-gemini-ai-tool/), [9to5Google](https://9to5google.com/2026/05/03/gemini-full-redesign/)
- Gemini gradient principles: sharp leading edges that fade at the tail, the circle as base shape, animations with a defined start and end, "inner motion" while thinking. [9to5Google](https://9to5google.com/2026/01/17/gemini-gradient-design/), [Google Design](https://design.google/library/gemini-ai-visual-design)
- Gemini overlay and Live: an edge glow, sparkle dots around the input, and Live as a small floating pill. [glow](https://9to5google.com/2024/08/23/gemini-glow-floating-overlay/), [sparkle](https://androidauthority.com/gemini-overlay-sparkling-animation-rollout-3729835), [Live](https://9to5google.com/2026/02/28/gemini-live-floating-redesign/)
- ChatGPT voice moved inline in the chat (Nov 2025). [TechCrunch](https://techcrunch.com/2025/11/25/chatgpts-voice-mode-is-no-longer-a-separate-interface/), [Engadget](https://www.engadget.com/ai/now-you-can-use-chatgpt-voice-without-leaving-your-chat-195000538.html)
- Siri: a voice-reactive edge glow instead of an orb. [9to5Mac](https://9to5mac.com/2024/11/03/new-apple-intelligence-siri-looks-different-works-the-same/), [iOS 27](https://9to5mac.com/2026/04/19/apple-has-already-teased-siris-new-design-coming-in-ios-27/)
- Perplexity: inline citation chips, an "N sources" stack, and "Completed N steps". [teardown](https://aiuxplayground.com/teardowns/perplexity/citations)
- Claude desktop: pinned chats and a hover "···" menu. [support](https://support.claude.com/en/articles/18694317-get-started-with-the-new-look-in-claude)
- Raycast AI: an always-on-top chat, a model picker in the title bar, and a near-black canvas. [manual](https://manual.raycast.com/ai/chat), [1.69](https://www.raycast.com/changelog/macos-v1/1-69-0.md), [design.md (third-party)](https://www.webdesignhot.com/design.md/raycast/)
- Microsoft Copilot: Mico was pulled back; the 2026 redesign uses less colour. [Engadget](https://engadget.com/2183246/microsoft-debuts-a-more-buttoned-up-look-for-copilot), [MS blog](https://microsoft.com/en-us/microsoft-365/blog/2026/05/28/introducing-a-new-design-for-microsoft-365-copilot)

## 4. Prioritized improvements

**High**
1. Void palette with contrast-checked text (below). Drop or freeze the light theme (`tokens.css`, `settings.js:94-100`, `index.html:7-14`).
2. Purple as light, not paint: neutral-black surfaces, with purple only on hairlines, focus glow, the working glow, links and selection.
3. An ambient "working" glow along the top edge or behind the composer instead of the 10px `.tp-glyph`, driven by one CSS variable the black hole can share (`#win[data-busy]`).
4. Home built around the greeting (28-32px under the clock) and a floating pill input. Hide the empty divider and agenda, and fade the widget row out at the bottom.
5. Style `.file-row*` and `.col-filter`, make the topbar status real, and hide the dead search.
6. Voice inline in the conversation. Keep `listening.js` as an optional full-screen stage, a natural home for the black hole.

**Medium**
7. Answer typography: Inter 400, 15.5px/1.65, about 68ch wide, and an IO glyph on the first message of each turn instead of per-message avatars.
8. Sources as an 11-12px chip row, with "N sources" opening the inspector.
9. Useful empty states: conversation suggestions, a library drop zone, an explanation in Memory, quick-add in Tasks.
10. Elevation: `--surface-1` + 1px `--edge` + `inset 0 1px 0 rgba(196,181,253,.05)`.
11. Motion: one easing (`cubic-bezier(.2,.8,.2,1)`) and 120/240/420ms. Drop the endless `.ch-orb` breathe and the `io-jig` jiggle.
12. Settings: a custom switch, an × close button, plain copy, and Backend/Widgets sections.

**Low**
13. Consistent back chevron to standby (matching Esc), and tooltips on the ask-bar icons.
14. A 4/8/12/16/24/32/48 spacing scale.
15. Generic placeholders.
16. Pinned chats and a "···" menu in history.

### Palette (WCAG 2.x contrast)

| Token | Hex | Use | Text contrast |
|---|---|---|---|
| `--void` | `#050407` | ground | — |
| `--surface-1` | `#0e0c15` | cards, rails | — |
| `--surface-2` | `#14111e` | composer, hover | — |
| `--surface-3` | `#1b1728` | sheet, popovers | — |
| `--edge` | `rgba(167,139,250,.10)` | borders | — |
| `--edge-strong` | `rgba(167,139,250,.22)` | focus/active | — |
| `--ink` | `#ece9f5` | primary | 17.1 / 14.6 |
| `--ink-2` | `#b4aec8` | secondary | 9.6 / 8.2 |
| `--ink-3` | `#8a84a3` | labels (min for 9-11px) | 5.8 / 4.9 AA |
| `--ink-4` | `#5f5a73` | decorative only | 3.1 fails |
| `--accent` | `#a78bfa` | links, active icons | 7.5 / 6.4 |
| `--accent-soft` | `#c4b5fd` | hover, highlights | 11.1 / 9.5 |
| `--accent-fill` | `#6d28d9` | primary buttons | white 7.1 |
| `--flare` | `#e879f9` | glow leading edge only | 8.3 |
| `--danger` | `#f87171` | | 7.4 |
| `--ok` | `#6ee7b7` | | 13.4 |

Glow: `radial-gradient(60% 40% at 50% 0%, rgba(139,92,246,.28), rgba(232,121,249,.10) 40%, transparent 70%)`.

### Type, spacing, motion tokens

- **Fonts:** Inter 400/500 for UI (300 only at 40px+); Plex Mono 400 for times, counts and keys.
- **Type scale:** `--fs-xs` 11/1.4 (nothing below 11px), `--fs-sm` 12.5/1.45, `--fs-md` 15/1.6, `--fs-lg` 18/1.4, `--fs-xl` 28/1.2, `--fs-display` clamp(72px,13vw,148px)/.9. Mono labels at .08em letter-spacing.
- **Spacing:** `--s-1..7` = 4/8/12/16/24/32/48.
- **Radius:** 8/14/20/999.
- **Motion:** `--ease` cubic-bezier(.2,.8,.2,1); 120/240/420ms.

## 5. Quick wins (each under an hour)

1. Swap the dark-block values in `tokens.css` for the void palette (about 70% of the look, no markup changes).
2. Raise 9-10px labels to 11px with the new `--ink-3`; fix `.kicker.accent`.
3. Body weight 300 → 400 (`.io-body`, `.askbar-in`, composer, `.agenda-row`).
4. Edge plus inner highlight on `.wcard/.card/.askbar/.composer/.settings`.
5. Pill ask bar and composer with a focus glow.
6. Hide the empty `.hair`; enlarge and raise the greeting.
7. CSS for `.file-row*` and `.col-filter`.
8. Settings: × close button and a styled switch.
9. A real or removed backend status; hide the dead search.
10. Generic placeholders, and a bottom fade mask on widgets.
11. Quick-add in the tasks window.
