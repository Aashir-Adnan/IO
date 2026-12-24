"""Questions Python answers exactly, with no model call (rules/llm-boundaries.md:
the model never does arithmetic or date arithmetic).

- arithmetic: "what's 17 * 23", "15% of 80", "square root of 144", "2 to the power of 10"
- units: "convert 5 miles to km", "20 degrees Celsius in Fahrenheit", "how many ounces in 3 pounds"
- dates: "what's the date today", "what day is it tomorrow", "what day is Christmas",
  "how many days until New Year's"

`answer(text, now)` returns the reply, or None when the message is not one of
these (currency and anything live are left to the other paths).
"""
from __future__ import annotations

import ast
import math
import operator
import re
from datetime import datetime

__all__ = ["answer"]

_ASK = r"^\W*(?:(?:hey|ok|okay|so|quick\s+one|quick\s+question)[,\s]+)*(?:(?:can|could)\s+you\s+(?:tell\s+me\s+)?|please\s+)?"
_NUM = r"-?\d[\d,]*(?:\.\d+)?|-?\.\d+"

# ------------------------------------------------------------------ arithmetic
_WORD_OPS = [
    (r"\bmultiplied\s+by\b|\btimes\b|×|\bx\b(?=\s*[\d(.])", "*"),
    (r"\bdivided\s+by\b|÷|\bover\b", "/"),
    (r"\bplus\b|\band\b(?=\s*[\d(.])", "+"),
    (r"\bminus\b|\bless\b", "-"),
    (r"\bto\s+the\s+power\s+of\b|\bto\s+the\b|\braised\s+to\b|\*\*", "^"),
]
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}


def _eval(expr: str) -> float | None:
    """A bounded arithmetic evaluator: numbers, + - * / ^ % and brackets only."""
    expr = expr.replace("^", "**").replace(",", "")
    if not re.fullmatch(r"[\d.\s+\-*/()%]+", expr) or not re.search(r"\d", expr):
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and (abs(b) > 100 or abs(a) > 1e6):
                raise ValueError("too big")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        raise ValueError("not arithmetic")
    try:
        v = ev(tree)
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return float(v)


def _fmt(v: float) -> str:
    if v == int(v) and abs(v) < 1e15:
        return f"{int(v):,}"
    s = f"{v:,.4f}".rstrip("0").rstrip(".")
    return s if abs(v) >= 0.001 else f"{v:.3g}"


def _n(s: str) -> float:
    return float(s.replace(",", ""))


_PCT_OF = re.compile(rf"(?P<p>{_NUM})\s*(?:%|percent|per\s*cent)\s+of\s+(?P<n>{_NUM})", re.I)
_WHAT_PCT = re.compile(rf"(?:what\s+(?:percent(?:age)?|%)\s+(?:is|of)\s+(?P<a>{_NUM})\s+(?:of|out\s+of)\s+(?P<b>{_NUM})"
                       rf"|(?P<a2>{_NUM})\s+is\s+what\s+(?:percent(?:age)?|%)\s+of\s+(?P<b2>{_NUM}))", re.I)
_ROOT = re.compile(rf"(?:square\s+root|sqrt|cube\s+root)\s+(?:of\s+)?(?P<n>{_NUM})", re.I)
_POWER_WORD = re.compile(rf"(?P<n>{_NUM})\s+(?P<w>squared|cubed)\b", re.I)
_CALC_LEAD = re.compile(
    _ASK + r"(?:what(?:'s|\s+is|\s+are|s)|calculate|compute|work\s+out|whats|how\s+much\s+is|solve|=)\s*", re.I)


def _arith(t: str) -> str | None:
    m = _PCT_OF.search(t)
    if m:
        return f"{_fmt(_n(m['p']))}% of {_fmt(_n(m['n']))} is {_fmt(_n(m['p']) * _n(m['n']) / 100)}."
    m = _WHAT_PCT.search(t)
    if m:
        a, b = _n(m["a"] or m["a2"]), _n(m["b"] or m["b2"])
        if b:
            return f"{_fmt(a)} is {_fmt(a / b * 100)}% of {_fmt(b)}."
    m = _ROOT.search(t)
    if m:
        x = _n(m["n"])
        if "cube" in m.group(0).lower():
            v = math.copysign(abs(x) ** (1 / 3), x)
            return f"The cube root of {_fmt(x)} is {_fmt(round(v, 6))}."
        if x >= 0:
            return f"The square root of {_fmt(x)} is {_fmt(round(math.sqrt(x), 6))}."
    lead = _CALC_LEAD.match(t)
    if not lead:
        return None
    expr = t[lead.end():].strip().rstrip("?.! ")
    expr = _POWER_WORD.sub(lambda mm: f"{mm['n']}^{2 if mm['w'].lower() == 'squared' else 3}", expr)
    for pat, op in _WORD_OPS:
        expr = re.sub(pat, op, expr, flags=re.I)
    if not re.search(r"\d\s*[-+*/^%]\s*[\d(.]", expr):
        return None                         # "what's 5" / "what is 2027" are not sums
    v = _eval(expr)
    if v is None:
        return None
    return f"{expr.strip()} = {_fmt(round(v, 10))}".replace("**", "^")


# ----------------------------------------------------------------------- units
# factor to the base unit of the dimension
_UNITS: dict[str, tuple[str, float]] = {}


def _u(dim: str, factor: float, *names: str) -> None:
    for n in names:
        _UNITS[n] = (dim, factor)


_u("len", 0.001, "mm", "millimetre", "millimetres", "millimeter", "millimeters")
_u("len", 0.01, "cm", "centimetre", "centimetres", "centimeter", "centimeters")
_u("len", 1.0, "m", "metre", "metres", "meter", "meters")
_u("len", 1000.0, "km", "kms", "kilometre", "kilometres", "kilometer", "kilometers")
_u("len", 0.0254, "in", "inch", "inches", '"')
_u("len", 0.3048, "ft", "foot", "feet", "'")
_u("len", 0.9144, "yd", "yard", "yards")
_u("len", 1609.344, "mi", "mile", "miles")
_u("mass", 0.001, "g", "gram", "grams", "gramme", "grammes")
_u("mass", 1.0, "kg", "kgs", "kilo", "kilos", "kilogram", "kilograms")
_u("mass", 0.028349523125, "oz", "ounce", "ounces")
_u("mass", 0.45359237, "lb", "lbs", "pound", "pounds")
_u("mass", 6.35029318, "st", "stone", "stones")
_u("mass", 1000.0, "tonne", "tonnes", "metric ton", "metric tons")
_u("vol", 0.001, "ml", "millilitre", "millilitres", "milliliter", "milliliters")
_u("vol", 1.0, "l", "litre", "litres", "liter", "liters")
_u("vol", 0.25, "cup", "cups")                      # metric cup (250 ml)
_u("vol", 0.005, "tsp", "teaspoon", "teaspoons")
_u("vol", 0.015, "tbsp", "tablespoon", "tablespoons")
_u("vol", 0.56826125, "pint", "pints")               # imperial
_u("vol", 4.54609, "gallon", "gallons")              # imperial
_u("vol", 0.0284130625, "fl oz", "fluid ounce", "fluid ounces")
_u("speed", 1.0, "km/h", "kmh", "kph", "kilometres per hour", "kilometers per hour")
_u("speed", 1.609344, "mph", "miles per hour")
_u("time", 1.0, "second", "seconds", "sec", "secs", "s")
_u("time", 60.0, "minute", "minutes", "min", "mins")
_u("time", 3600.0, "hour", "hours", "hr", "hrs", "h")
_u("time", 86400.0, "day", "days")
_u("time", 604800.0, "week", "weeks")
_u("area", 1.0, "square metre", "square metres", "square meter", "square meters", "sq m", "m2")
_u("area", 0.09290304, "square foot", "square feet", "sq ft", "ft2")
_u("area", 4046.8564224, "acre", "acres")
_u("area", 10000.0, "hectare", "hectares")
_TEMP = {"c": "C", "celsius": "C", "centigrade": "C", "f": "F", "fahrenheit": "F", "k": "K", "kelvin": "K"}

_UNIT_ALT = "|".join(sorted((re.escape(k) for k in _UNITS if len(k) > 1 or k in "mlg"), key=len, reverse=True))
_TEMP_ALT = r"(?:degrees?\s+|°\s*)?(?:celsius|centigrade|fahrenheit|kelvin|c|f|k)\b|°\s*[cfk]\b"
_CONVERT = re.compile(
    _ASK + rf"(?:convert\s+|what(?:'s|\s+is|\s+are)\s+|how\s+(?:much|many|far|long|heavy)\s+is\s+)?"
    rf"(?P<n>{_NUM})\s*(?P<a>{_UNIT_ALT}|{_TEMP_ALT})\s+(?:in|to|into|as)\s+(?:a\s+)?(?P<b>{_UNIT_ALT}|{_TEMP_ALT})\s*[?.!]*\s*$",
    re.I)
_HOW_MANY = re.compile(
    _ASK + rf"how\s+many\s+(?P<b>{_UNIT_ALT})\s+(?:are\s+)?(?:there\s+)?(?:in|to|make)\s+(?:a|an|one|(?P<n>{_NUM}))?\s*"
    rf"(?P<a>{_UNIT_ALT})\s*[?.!]*\s*$", re.I)


def _temp_unit(s: str) -> str | None:
    w = re.sub(r"^(?:degrees?\s+|°\s*)", "", s.strip().lower()).replace("°", "").strip()
    return _TEMP.get(w)


def _unit(s: str):
    return _UNITS.get(re.sub(r"\s+", " ", s.strip().lower()))


def _units(t: str) -> str | None:
    m = _CONVERT.match(t) or _HOW_MANY.match(t)
    if not m:
        return None
    n = _n(m["n"]) if m["n"] else 1.0
    ta, tb = _temp_unit(m["a"]), _temp_unit(m["b"])
    if ta and tb and ta != tb:
        c = {"C": n, "F": (n - 32) * 5 / 9, "K": n - 273.15}[ta]
        v = {"C": c, "F": c * 9 / 5 + 32, "K": c + 273.15}[tb]
        sym = {"C": "°C", "F": "°F", "K": " K"}
        return f"{_fmt(n)}{sym[ta]} is {_fmt(round(v, 2))}{sym[tb]}."
    ua, ub = _unit(m["a"]), _unit(m["b"])
    if not ua or not ub or ua[0] != ub[0]:
        return None
    v = n * ua[1] / ub[1]
    v = round(v, 2) if abs(v) >= 1 else float(f"{v:.3g}")
    return f"{_fmt(n)} {m['a'].strip()} is {_fmt(v)} {m['b'].strip()}" + (
        " (metric cup, 250 ml)." if "cup" in (m["a"] + m["b"]).lower() else ".")


# ----------------------------------------------------------------------- dates
_TODAY_Q = re.compile(
    _ASK + r"(?:what(?:'s|\s+is|s)\s+(?:the\s+)?(?:date|day)(?:\s+(?:it\s+)?(?:is\s+)?)?(?:\s+(?P<w1>today|tomorrow|"
    r"yesterday|on\s+.+|.+))?|what(?:'s|\s+is)\s+(?P<w2>today|tomorrow|yesterday)(?:'s)?\s+date|what\s+day\s+(?:of\s+the\s+week\s+)?"
    r"(?:is|was|will\s+be|does)\s+(?:it\s+)?(?P<w3>.+?)(?:\s+(?:fall\s+on|be|land\s+on))?|what\s+date\s+is\s+(?P<w4>.+?))"
    r"\s*[?.!]*\s*$", re.I)
_UNTIL = re.compile(_ASK + r"how\s+(?:many|long)\s+(?:days|weeks)?\s*(?:is\s+it\s+|are\s+there\s+|left\s+)?"
                    r"(?:until|till|til|to|before)\s+(?P<w>.+?)\s*[?.!]*\s*$", re.I)


def _dates(t: str, now: datetime) -> str | None:
    from io_assistant.resolve.dates import ground
    m = _TODAY_Q.match(t)
    if m:
        w = (m["w1"] or m["w2"] or m["w3"] or m["w4"] or "today").strip()
        w = re.sub(r"^(?:on|it|is)\s+", "", w, flags=re.I)
        w = re.sub(r"\s+(?:today|is it|is)$", "", w, flags=re.I) if w.lower() not in ("today",) else w
        if w.lower() in ("it", "today", "now", "it today", "today's"):
            w = "today"
        r = ground(w, now)
        if not r.ok or r.value is None:
            return None
        d = r.value.astimezone(now.tzinfo).date() if r.value.tzinfo else r.value.date()
        past = re.search(r"\b(?:was|did)\b", t, re.I)
        if past and d > now.date() and not re.search(r"\b\d{4}\b", w):
            try:
                d = d.replace(year=d.year - 1)          # "what day was the 1st of December?"
            except ValueError:
                return None
        rel = {0: "today", 1: "tomorrow", -1: "yesterday"}.get((d - now.date()).days)
        full = d.strftime("%A, %-d %B %Y")
        if w.lower() in ("today", "tomorrow", "yesterday"):
            return f"{w.capitalize()} is {full}."
        verb = "was" if d < now.date() else "is"
        name = w[0].upper() + w[1:]
        return f"{name} {verb} {full}" + (f" ({rel})." if rel else ".")
    m = _UNTIL.match(t)
    if m:
        r = ground(m["w"], now)
        if not r.ok or r.value is None:
            return None
        d = r.value.astimezone(now.tzinfo).date() if r.value.tzinfo else r.value.date()
        n = (d - now.date()).days
        if n < 0:
            return None
        if n == 0:
            return f"That's today ({d.strftime('%A, %-d %B')})."
        return f"{n} day{'s' if n != 1 else ''} until {m['w'].strip()} ({d.strftime('%A, %-d %B %Y')})."
    return None


def answer(text: str, now: datetime) -> str | None:
    t = (text or "").strip()
    if not t or len(t.split()) > 16:
        return None
    if re.search(r"\b(?:my|our|i|i'm|i've|me)\b", t, re.I) and not re.search(r"\bconvert\b", t, re.I):
        return None                          # about the user's own data: memory paths
    if re.search(r"(?:\$|£|€|¥|\b(?:dollars?|euros?|pounds?\s+sterling|quid|yen|rupees?|usd|eur|gbp)\b)", t, re.I) \
            and not re.search(r"\b(?:ounces?|oz|kg|kilos?|grams?|stone)\b", t, re.I):
        return None                          # currency needs a live rate
    return _units(t) or _dates(t, now) or _arith(t)
