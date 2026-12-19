"""Every piece of UI text uses IO's bundled fonts (Sora / Unbounded), never a
system font. Form controls don't inherit font by default, so app.css must
make them; IBM Plex Mono is kept only for genuinely code-like text."""
from __future__ import annotations

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
CSS = (FRONTEND / "app.css").read_text()

# selectors allowed to use var(--font-mono): code, paths, file contents, commits
MONO_OK = {
    ".file-path",
    ".upd-list",
    ".msg.io .io-body code",
    ".lib-insp-meta",
    ".file-dump",
    ".lightbox-doc-head",
    ".lightbox-doc-body",
    ".w-note code",
}


def _rules(css: str):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        yield m.group(1).strip(), m.group(2)


def test_form_controls_and_placeholders_inherit_the_page_font():
    rules = dict(_rules(CSS))
    controls = next(body for sel, body in rules.items()
                    if {"input", "textarea", "select"} <= {s.strip() for s in sel.split(",")})
    assert "font: inherit" in controls
    assert "font: inherit" in rules["::placeholder"]
    assert "font: inherit" in rules["button"]


def test_mono_font_only_on_code_like_text():
    offenders = [sel for sel, body in _rules(CSS)
                 if "--font-mono" in body and sel not in MONO_OK]
    assert offenders == []


def test_no_system_font_named_directly_in_css_or_templates():
    pat = re.compile(r"font(-family)?\s*:[^;\"'`]*\b(system-ui|sans-serif|monospace|Arial|Helvetica|Inter)\b")
    hits = []
    for p in [FRONTEND / "app.css", *FRONTEND.glob("views/*.js"),
              *FRONTEND.glob("components/*.js"), *FRONTEND.glob("widgets/*.js"), FRONTEND / "index.html"]:
        hits += [f"{p.name}: {m.group(0)}" for m in pat.finditer(p.read_text())]
    assert hits == []


def test_templates_no_longer_use_a_mono_class_for_labels():
    hits = []
    for p in [*FRONTEND.glob("views/*.js"), *FRONTEND.glob("components/*.js"), *FRONTEND.glob("widgets/*.js")]:
        hits += [p.name for line in p.read_text().splitlines()
                 if re.search(r"class(Name)?\s*=\s*[\"'`][^\"'`]*\bmono\b", line)]
    assert hits == []


def test_type_is_large_enough_to_read():
    # readable at a normal viewing distance: labels >= 11px, text >= 12px,
    # and no light (<400) weights on text under 20px (they break up on black)
    small, light = [], []
    for sel, body in _rules(CSS):
        for m in re.finditer(r"font: *(?:(\d{3}) )?([\d.]+)px[^;]*var\(--font-(\w+)\)", body):
            w, px, fam = int(m.group(1) or 400), float(m.group(2)), m.group(3)
            if px < (11 if fam == "heading" else 11.5 if fam == "mono" else 12):
                small.append(f"{sel}: {px}px")
            if w < 400 and px < 20:
                light.append(f"{sel}: {w}")
        for m in re.finditer(r"font-size: *([\d.]+)px", body):
            if float(m.group(1)) < 11:
                small.append(f"{sel}: {m.group(1)}px")
    assert small == [] and light == []
