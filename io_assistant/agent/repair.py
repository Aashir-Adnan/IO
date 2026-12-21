"""Deterministic tool-call repair for local models.

Small local models often put the tool call in the message *content* instead of
Ollama's structured `tool_calls`, or write damaged JSON. This module recovers
those calls in pure Python. It only *proposes*: every recovered call still goes
through `tools.validate_args` and the AccessGate in `FsTools.run`, exactly like
a native call. Nothing here runs a tool. Content it doesn't recognise as a call
to an offered tool stays a normal text reply (empty result).

Formats recognised (first that yields a call wins):
  Gemma 4      <|tool_call>call:name{key:<|"|>str<|"|>,n:1}<tool_call|>
  Qwen/Hermes  <tool_call>{"name": .., "arguments": {..}}</tool_call> (also a
               list inside, a missing closer, and <|tool_call|>..<|/tool_call|>)
  XML          <function=name><parameter=key>value</parameter></function>
  fenced       ```json {..} / [..] ```  and  ```tool_code name(k="v") ```
  Python call  [name(k="v"), other(k=1)]  /  print(default_api.name(k="v"))
  plain JSON   {"name": .., "arguments"|"parameters"|"args"|"input": ..}
               anywhere in the text, incl. Llama {"type": "function", ..} and
               OpenAI {"function": {"name": .., "arguments": "<json string>"}}

JSON repairs (`repair_json`): trailing commas, single-quoted strings, unquoted
keys, bare string values, Python True/False/None, raw newlines in strings,
unclosed strings / braces / brackets, and arguments given as a JSON string.

The format list and the Gemma 4 `<|"|>` string handling follow the parser in
claude-code-local (proxy/server.py, scripts/test_parse_tool_calls.py), whose
licence asks that this notice travel with derived work:

    MIT License — Copyright (c) 2026 Matt Macosko
    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to
    deal in the Software without restriction, including without limitation the
    rights to use, copy, modify, merge, publish, distribute, sublicense, and/or
    sell copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions: The above copyright
    notice and this permission notice shall be included in all copies or
    substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS",
    WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.

The code here is IO's own (a character-level JSON repairer, `ast` for Python
calls); no source was copied verbatim.
"""
from __future__ import annotations

import ast
import json
import re

__all__ = ["repair_json", "recover_calls", "resolve_name"]

_ARG_KEYS = ("arguments", "parameters", "args", "input")
_NAME_KEYS = ("name", "tool", "tool_name")
_NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][-+]?\d+)?$")
_LITERALS = {"true": "true", "false": "false", "null": "null", "none": "null"}
_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}


# --- JSON repair ------------------------------------------------------------

def repair_json(raw: str):
    """Parse `raw` as JSON, repairing the usual model damage. None if hopeless."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    s = raw.strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    try:
        return json.loads(_repair_text(s))
    except (json.JSONDecodeError, RecursionError):
        return None


def _last_sig(out: list[str]) -> str:
    for piece in reversed(out):
        t = piece.strip()
        if t:
            return t[-1]
    return ""


def _drop_trailing_comma(out: list[str]) -> None:
    while out and not out[-1].strip():
        out.pop()
    if out and out[-1].rstrip().endswith(","):
        out[-1] = out[-1].rstrip()[:-1]


def _repair_text(s: str) -> str:
    out: list[str] = []
    stack: list[str] = []
    quote: str | None = None          # the quote char of the open string
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if quote:                     # inside a string: emit as a JSON string
            if ch == "\\" and i + 1 < n:
                nxt = s[i + 1]
                out.append("'" if nxt == "'" else ch + nxt)
                i += 2
            elif ch == quote:
                out.append('"')
                quote = None
                i += 1
            else:
                out.append('\\"' if ch == '"' else _ESCAPES.get(ch, ch))
                i += 1
            continue
        if ch in "\"'":
            quote = ch
            out.append('"')
            i += 1
        elif ch in "{[":
            stack.append(ch)
            out.append(ch)
            i += 1
        elif ch in "}]":
            _drop_trailing_comma(out)
            want = "{" if ch == "}" else "["
            if stack and stack[-1] == want:
                stack.pop()
            out.append(ch)
            i += 1
        elif ch in ",:" or ch.isspace():
            out.append(ch)
            i += 1
        elif stack and stack[-1] == "{" and _last_sig(out) in "{,":
            j = i                     # an unquoted key, up to its ':'
            while j < n and s[j] not in ':{}[],"\'' and not s[j].isspace():
                j += 1
            out.append(json.dumps(s[i:j]))
            i = max(j, i + 1)
        else:
            j = i                     # a bare value, up to the next delimiter
            while j < n and s[j] not in ",}]\n":
                j += 1
            tok = s[i:j].strip()
            lit = _LITERALS.get(tok.lower())
            if lit:
                out.append(lit)
            elif _NUMBER.match(tok):
                out.append(tok)
            else:
                out.append(json.dumps(tok))
            i = max(j, i + 1)
    if quote:
        out.append('"')
    if _last_sig(out) == ":":
        out.append("null")
    for opener in reversed(stack):
        _drop_trailing_comma(out)
        out.append("}" if opener == "{" else "]")
    _drop_trailing_comma(out)
    return "".join(out)


# --- recovering calls -------------------------------------------------------

def resolve_name(name, tool_names: set[str]) -> str | None:
    """Exact name, else a namespaced or differently-cased one if unambiguous."""
    if not isinstance(name, str) or not name.strip():
        return None
    name = name.strip()
    if name in tool_names:
        return name
    for prefix in ("default_api.", "functions.", "tools."):
        if name.startswith(prefix) and name[len(prefix):] in tool_names:
            return name[len(prefix):]
    folded = [t for t in tool_names if t.lower() == name.lower()]
    return folded[0] if len(folded) == 1 else None


def _decode_args(args):
    if isinstance(args, dict):
        return args
    if isinstance(args, str):
        v = repair_json(args)
        return v if isinstance(v, dict) else None
    return None


def _as_call(obj, tool_names: set[str]) -> tuple[str, dict] | None:
    if not isinstance(obj, dict):
        return None
    fn = obj.get("function")
    if isinstance(fn, dict):                     # OpenAI {"function": {...}}
        return _as_call(fn, tool_names)
    name = next((obj[k] for k in _NAME_KEYS if isinstance(obj.get(k), str)), None)
    if name is None and isinstance(fn, str):
        name = fn
    key = next((k for k in _ARG_KEYS if k in obj), None)
    if key is None:
        return None
    resolved = resolve_name(name, tool_names)
    args = _decode_args(obj[key])
    if resolved is None or args is None:
        return None
    return resolved, args


def _from_json_value(v, tool_names) -> list[tuple[str, dict]]:
    items = v if isinstance(v, list) else [v]
    return [c for c in (_as_call(x, tool_names) for x in items) if c]


_THINK = re.compile(r"<think>.*?</think>", re.S)
_GEMMA = re.compile(r"(?:<\|tool_call>|<tool_call:)(.*?)<tool_call\|>", re.S)
_GEMMA_BODY = re.compile(r"\s*(?:call:)?([\w.-]+)\s*(\{.*\})\s*$", re.S)
_GEMMA_STR = re.compile(r'<\|"\|>(.*?)<\|"\|>', re.S)
_TAGGED = (re.compile(r"<tool_call>(.*?)(?:</tool_call>|(?=<tool_call>)|$)", re.S),
           re.compile(r"<\|tool_call\|>(.*?)(?:<\|/tool_call\|>|$)", re.S))
_XML_FN = re.compile(r"<function=([\w.-]+)>(.*?)(?:</function>|$)", re.S)
_XML_PARAM = re.compile(r"<parameter=(\w+)>\s*(.*?)\s*(?:</parameter>|(?=<parameter=)|$)", re.S)
_FENCE = re.compile(r"```([\w-]*)[ \t]*\n?(.*?)```", re.S)
_PY_LANGS = {"tool_code", "tool_call", "python", "py"}
_PY_WHOLE = re.compile(r"^\[?\s*(?:print\()?\s*[\w.]+\(.*\)\s*\)?\s*\]?$", re.S)


def _gemma(text, tool_names):
    found = []
    for body in _GEMMA.findall(text):
        m = _GEMMA_BODY.match(body)
        if not m:
            continue
        name = resolve_name(m.group(1), tool_names)
        args = repair_json(_GEMMA_STR.sub(lambda g: json.dumps(g.group(1)), m.group(2)))
        if name and isinstance(args, dict):
            found.append((name, args))
    return found


def _xml(body, tool_names):
    found = []
    for fname, inner in _XML_FN.findall(body):
        name = resolve_name(fname, tool_names)
        if name:
            found.append((name, {k: v for k, v in _XML_PARAM.findall(inner)}))
    return found


def _tagged(text, tool_names):
    found = []
    for rx in _TAGGED:
        for body in rx.findall(text):
            body = body.strip()
            if body.startswith("<function="):
                found += _xml(body, tool_names)
            else:
                found += _from_json_value(repair_json(body), tool_names)
    return found


def _py_calls(src: str, tool_names) -> list[tuple[str, dict]]:
    try:
        tree = ast.parse(src.strip(), mode="eval").body
    except (SyntaxError, ValueError):
        return []
    nodes = list(tree.elts) if isinstance(tree, (ast.List, ast.Tuple)) else [tree]
    found = []
    for node in nodes:
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "print" and len(node.args) == 1):
            node = node.args[0]
        if not isinstance(node, ast.Call) or node.args:
            return []
        f = node.func
        fname = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        name = resolve_name(fname, tool_names)
        if name is None:
            return []
        try:
            args = {k.arg: ast.literal_eval(k.value) for k in node.keywords if k.arg}
        except (ValueError, SyntaxError):
            return []
        found.append((name, args))
    return found


def _json_objects(src: str, tool_names) -> list[tuple[str, dict]]:
    """Every call-shaped JSON object in `src`; the last may be unterminated."""
    dec = json.JSONDecoder()
    found, i = [], 0
    while True:
        start = src.find("{", i)
        if start < 0:
            return found
        try:
            v, end = dec.raw_decode(src, start)
        except json.JSONDecodeError:
            v = repair_json(_balanced(src, start))
            end = start + len(_balanced(src, start))
        call = _as_call(v, tool_names) if isinstance(v, dict) else None
        if call:
            found.append(call)
            i = max(end, start + 1)
        else:
            i = start + 1


def _balanced(src: str, start: int) -> str:
    """From `start`, the text up to the brace that closes it (or the end)."""
    depth, quote, i = 0, None, start
    while i < len(src):
        ch = src[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
        i += 1
    return src[start:]


def _fenced(text, tool_names):
    found = []
    for lang, body in _FENCE.findall(text):
        body = body.strip()
        if lang.lower() in _PY_LANGS or (not body.startswith(("{", "[")) and _PY_WHOLE.match(body)):
            found += _py_calls(body, tool_names)
        elif body.startswith("["):
            found += _from_json_value(repair_json(body), tool_names)
        elif body.startswith("{"):
            found += _json_objects(body, tool_names)
    return found


def recover_calls(text: str, tool_names: set[str]) -> list[tuple[str, dict]]:
    """(name, args) for each tool call written into `text`; [] means plain text."""
    if not tool_names or not text or not text.strip():
        return []
    text = _THINK.sub("", text)
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    stripped = text.strip()
    strategies = (
        lambda: _gemma(text, tool_names),
        lambda: _tagged(text, tool_names),
        lambda: _xml(text, tool_names),
        lambda: _fenced(text, tool_names),
        lambda: _py_calls(stripped, tool_names) if _PY_WHOLE.match(stripped) else [],
        lambda: _json_objects(text, tool_names),
    )
    for strategy in strategies:
        found = strategy()
        if found:
            return _dedupe(found)
    return []


def _dedupe(found):
    seen, out = set(), []
    for name, args in found:
        key = (name, json.dumps(args, sort_keys=True, default=str))
        if key not in seen:
            seen.add(key)
            out.append((name, args))
    return out
