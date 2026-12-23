"""The spacing / type / radius scales (frontend/tokens.css) are the only source
of padding, margin, gap, font-size and radius values in app.css: no one-off px.
Re-run the migration (a sibling branch added CSS?) with the ux-tokenize script
documented in .claude/skills/frontend.md."""
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
CSS = (FRONTEND / "app.css").read_text()
TOKENS = (FRONTEND / "tokens.css").read_text()
SKIP = re.compile(r"calc\(|clamp\(|min\(|max\(|env\(")


def _decls(prop_re):
    for m in re.finditer(rf"(?<![\w-])({prop_re})\s*:([^;{{}}]+)", CSS):
        if not SKIP.search(m.group(2)):
            yield m.group(1), m.group(2).strip()


def test_spacing_is_on_the_scale():
    bad = []
    for prop, val in _decls(r"(?:padding|margin|gap|row-gap|column-gap)(?:-(?:top|right|bottom|left|inline|block))?"):
        for n in re.findall(r"(?<![\w.-])(\d+(?:\.\d+)?)px", val):
            if 2 <= float(n) <= 48:
                bad.append(f"{prop}: {val}")
    assert not bad, bad[:10]


def test_type_and_radius_are_tokens():
    bad = [f"{p}: {v}" for p, v in _decls("font-size") if re.fullmatch(r"\d+(\.\d+)?px", v)]
    bad += [f"{p}: {v}" for p, v in _decls("border-radius")
            if any(4 <= float(n) <= 18 for n in re.findall(r"(?<![\w.-])(\d+(?:\.\d+)?)px", v))]
    assert not bad, bad[:10]


def test_scales_are_defined():
    for t in ("--sp-1", "--sp-2", "--sp-3", "--sp-4", "--sp-6", "--fs-xs", "--fs-sm", "--fs-md", "--fs-xl",
              "--r-sm", "--r-md", "--pane-w", "--aside-w", "--sheet-w", "--hit", "--ease-out", "--dur-base"):
        assert re.search(rf"{t}:", TOKENS), t


def test_every_var_used_in_app_css_exists():
    defined = set(re.findall(r"(--[\w-]+)\s*:", TOKENS + CSS))
    used = set(re.findall(r"var\((--[\w-]+)", CSS))
    set_by_js = {"--a", "--b", "--depth", "--orb-level", "--orb-size", "--i", "--level"}   # inline styles
    assert not (used - defined - set_by_js), sorted(used - defined - set_by_js)
