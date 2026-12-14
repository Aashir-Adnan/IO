# Skill: add a home-screen widget

Read `knowledge/home-widgets.md` first.

1. **Backend data (if any)** — a module in `io_assistant/widgets/` and a route
   in `service/app.py`, TDD against the real DB (`tests/test_widgets_*.py`).
   Any non-local host needs a case in `rules/local-first.md` first, called by
   the *service*, never the browser.
2. **Frontend** — `frontend/widgets/<name>.js` exporting
   `mount<Name>(el, ctx, { size, id, settings, tools })`, returning a cleanup fn.
   - Show the minimum that is useful; extra text goes in a `title` tooltip.
   - Don't size for overflow: the card is a fixed tile and `autoscroll.js`
     scrolls anything taller. Don't add your own scrolling.
   - Managing entries (add / remove / change) lives behind one small button
     you `prepend` to `tools` (null in edit mode — check it).
   - Per-widget state goes through `settings.get()/set()` (saved in
     widgets.json), never `localStorage`.
   - Styles in `app.css` under the widget section, tokens only (black + violet).
3. **Register** — `widgets/index.js` `WIDGETS` (+ `defaultLayout()` if premade)
   and the type literal in `io_assistant/widgets/store.py` `WidgetItem.type`.
4. **Pure logic** (parsing, timing, formatting) in its own module, node-tested
   like `tests/test_frontend_tz.py`.
5. Check it in the real window (`run-local.md`) at S / M / L.
