"""Name repair for the orchestrator (a mixin, so orchestrator.py stays small).

* ``_name_fix``      guard: "no, it's A-L A-M-E-E-R" renames the person / place
                     the last turn stored, remembers the mishearing as an alias.
* ``_repair_names``  voice turns: known names mangled by speech-to-text are
                     fixed (confident) or confirmed with one question (unsure).
* ``cont_name``      continuations of the two questions this asks.

Deterministic throughout (llm-boundaries.md): parsing, matching, renaming. The
model is never called here.
"""
from __future__ import annotations

import re

from io_assistant.conversation.pending import Candidate, PendingQuestion, match_answer
from io_assistant.progress import emit as _emit
from io_assistant.resolve import names as nm
from io_assistant.resolve.phonetic import apply_hits, find_hits, similarity
from io_assistant.resolve.phonetic import COMMON
from io_assistant.resolve.spelling import looks_like_name, parse_spelling

_UNDO = re.compile(r"^\W*(?:ok(?:ay)?\W+)?(?:undo(?:\s+(?:that|it))?|forget\s+(?:it|that)|"
                   r"don'?t\s+remember\s+(?:it|that))\W*$", re.I)
_FORGET = re.compile(r"^\W*forget\s+(?:that\s+)?[\"“']?(?P<heard>[^\"”']{3,40}?)[\"”']?\s+"
                     r"(?:means?|is|=)\s+(?P<name>.{2,40}?)\W*$", re.I)


_RENAME = re.compile(r"^\W*(?:rename|change|correct)\s+(?P<old>.{2,40}?)\s+(?:to|into)\s+(?P<new>.{2,60}?)\W*$", re.I)
_APPOS = re.compile(r"\s*,\s*(?:that'?s|that\s+is|it'?s|i\s+mean|i\s+meant|meaning|spelled)\s+"
                    r"(?P<good>[A-Z][\w'’-]*(?:\s+[A-Z][\w'’-]*){0,2})")
_PAREN = re.compile(r"\s*\((?P<good>[A-Za-z][A-Za-z'’.\-]*(?:\s+[A-Za-z][A-Za-z'’.\-]*){0,2})\)")
_W = re.compile(r"[\w'’-]+")


def _is_common(s: str) -> bool:
    return all(w in COMMON for w in re.findall(r"[a-z]+", s.lower()))


def inline_corrections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """"dinner at a neice (al ameer)" / "at a neice, that's Al Ameer": the
    parenthetical or appositive corrects the span just before it (as many words
    as the correction has). Returns the text with the span replaced by the
    correct name and the (heard, correct) pairs to remember. No model."""
    pairs: list[tuple[str, str]] = []
    for rx in (_PAREN, _APPOS):
        while True:
            for mt in rx.finditer(text):
                good = mt.group("good").strip()
                gw = good.split()
                before = [w for w in _W.finditer(text[:mt.start()])]
                if (len(before) < len(gw) or not looks_like_name(good, strict_case=False)
                        or _is_common(good)):
                    continue
                bad_m = before[-len(gw):]
                bad = text[bad_m[0].start():bad_m[-1].end()]
                if (bad.lower() == good.lower() or not any(
                        w[0].islower() or w.lower() in COMMON for w in bad.split())):
                    continue            # "Dan (Sam)": two names, not a mishearing
                if rx is _PAREN and good.islower():
                    good = good.title()
                text = text[:bad_m[0].start()] + good + text[mt.end():]
                pairs.append((bad, good))
                break
            else:
                break
    return text, pairs


class NameFixMixin:
    # ---------------------------------------------------------------- spell-out
    def _name_fix(self, session, text, now, *, source, captured_at):
        """A spell-out never overwrites by guesswork: only an entity the last
        turn created (and nothing else uses) can be renamed; two candidates
        that fit equally, or one that does not fit, are asked about; an
        existing entity of that name is merged into only after a yes."""
        kw = dict(source=source, captured_at=captured_at, marker="namefix")
        f = _FORGET.match(text)
        if f:
            return self._forget_named(session, text, f, source=source, captured_at=captured_at)
        rn = _RENAME.match(text)
        if rn:
            return self._explicit_rename(session, text, rn, **kw)
        sp = parse_spelling(text)
        if sp is None:
            return None
        targets = nm.last_targets(session, now)
        same = [t for t in targets if t.name.lower() == sp.name.lower()]
        news = [t for t in targets if t.new and t not in same]
        if not news:
            if same:
                return self._say(session, text, f"It's already {same[0].name}.", **kw)
            if not sp.spelled:
                return None                  # "no, it's Mary" with nothing stored: a normal turn
            return self._say(session, text, "I didn't save a new name last turn, so I haven't "
                             'changed anything. Tell me which one: "rename <name> to '
                             f'{sp.name}".', **kw)
        others = [t for t in targets if t not in news]
        if len(news) == 1:
            t = news[0]
            if similarity(t.name, sp.name) >= 0.5:
                return self._do_rename(session, text, t, sp.name, targets, **kw)
            return self._ask_pick(session, text, news, sp.name, **kw)
        scored = sorted(((similarity(t.name, sp.name), t) for t in news), key=lambda x: -x[0])
        if scored[0][0] >= 0.6 and scored[0][0] - scored[1][0] >= 0.15:
            return self._do_rename(session, text, scored[0][1], sp.name, targets, **kw)
        return self._ask_pick(session, text, news, sp.name, **kw)

    def _ask_pick(self, session, text, news, name, **kw):
        cands = [Candidate(str(i), f'the {t.kind} "{t.name}"', {"kind": t.kind, "id": t.id})
                 for i, t in enumerate(news, 1)]
        if len(news) == 1:
            q = f'Is {cands[0].label} the one to rename to {name}? Nothing has changed yet.'
        else:
            q = (f"Which one is {name}: " + " or ".join(f"{i}. {c.label}" for i, c in
                                                      enumerate(cands, 1))
                 + "? Say the number, or no to leave them as they are.")
        return self._say(session, text, q, ask=PendingQuestion(
            handler="name_pick", original=text, question=q, candidates=cands,
            yes_no=len(news) == 1, args={"name": name}), **kw)

    def _do_rename(self, session, text, t, name, targets, **kw):
        twin = nm.find_twin(session, t.kind, name, t.id)
        if twin is not None:
            q = (f'I\'ll point this to your existing {name} and drop the empty {t.kind} '
                 f'"{t.name}". OK?')
            return self._say(session, text, q, ask=PendingQuestion(
                handler="name_merge", original=text, question=q, yes_no=True,
                args={"kind": t.kind, "id": t.id, "name": t.name, "twin": twin.id}), **kw)
        _emit("Fixing a name", name)
        snap = nm.rename(session, t, name)
        unchanged = [x.name for x in targets if (x.kind, x.id) != (t.kind, t.id)]
        msg = f'Changed {t.kind} "{snap["old"]}" -> "{name}".'
        if unchanged:
            msg += f" {_and(unchanged)} unchanged."
        if snap["remembered"]:
            msg += f' I\'ll remember "{snap["remembered"]}" means {name}.'
        msg += ' Say "undo" to put it back.'
        return self._undoable(session, text, msg, snap, **kw)

    def _undoable(self, session, text, msg, snap, **kw):
        return self._say(session, text, msg, ask=PendingQuestion(
            handler="name_undo", original=text, question=msg, yes_no=True,
            args={"snap": snap}), **kw)

    def _explicit_rename(self, session, text, rn, **kw):
        """"rename a neice to Al Ameer": the user names the target, so it may be
        any known entity, not only last turn's."""
        old = rn.group("old").strip(" \"'").lower()
        new = parse_spelling("spelled " + rn.group("new"))
        if new is None:
            return None
        hits = [k for k in nm.load_known(session) if k.kind in ("person", "place")
                and (k.name.lower() == old or old in {a.lower() for a in k.aliases})]
        if len(hits) != 1:
            return None
        k = hits[0]
        return self._do_rename(session, text, nm.Target(k.kind, k.id, k.name, True), new.name,
                               [], **kw)

    def _forget_named(self, session, text, f, *, source, captured_at):
        heard, name = f.group("heard").strip(), f.group("name").strip()
        for k in nm.load_known(session):
            if k.name.lower() == name.lower() and nm.forget_alias(session, k.kind, k.id, heard):
                return self._say(session, text, f'Forgotten: "{heard}" no longer means {k.name}.',
                                 source=source, captured_at=captured_at, marker="namefix")
        return None

    def _remember_inline(self, session, pairs, res):
        """After a turn that carried "a neice (al ameer)": the entity now named
        Al Ameer remembers what was heard."""
        said = []
        for heard, good in pairs:
            for k in nm.load_known(session):
                if k.name.lower() == good.lower() and heard.lower() not in {a.lower() for a in k.aliases}:
                    row = session.get({"person": nm.m.Person, "place": nm.m.Place,
                                       "item": nm.m.Item}[k.kind], k.id)
                    row.aliases = [*(row.aliases or []), heard]
                    said.append(f'"{heard}" means {good}')
                    break
        session.flush()
        if said:
            res.message += f" I'll remember {_and(said)}."
        return res

    # ----------------------------------------------------------- voice repair
    def _repair_names(self, session, text, *, source, captured_at, history):
        """The text with confident repairs applied, or a HandleResult asking
        "Did you mean X?" for the first unsure one."""
        if parse_spelling(text) is not None:
            return text
        hits = find_hits(text, nm.load_known(session))
        if not hits:
            return text
        sure = [h for h in hits if h.action == "replace"]
        unsure = [h for h in hits if h.action == "ask"]
        fixed = apply_hits(text, sure)
        if not unsure:
            _emit("Fixed a name", ", ".join(f"{h.heard} -> {h.name}" for h in sure))
            return fixed
        h = unsure[0]
        shift = sum(len(x.name) - (x.end - x.start) for x in sure if x.start < h.start)
        q = f"Did you mean {h.name}?"
        ask = PendingQuestion(
            handler="name_fix", original=fixed, question=q, yes_no=True,
            candidates=[Candidate("1", h.name, {"name": h.name})],
            args={"start": h.start + shift, "end": h.end + shift, "heard": h.heard,
                  "kind": h.kind, "id": h.id, "name": h.name})
        return self._say(session, text, q, source=source, captured_at=captured_at,
                         marker="clarify", ask=ask)

    # ------------------------------------------------------------ continuations
    def cont_name(self, session, ask, text, *, history, source, captured_at):
        """Answers to the name questions; None when ``text`` is not one."""
        a = ask.args
        kw = dict(source=source, captured_at=captured_at, marker="namefix")
        if ask.handler == "name_undo":
            if not _UNDO.match(text):
                return None
            snap = a["snap"]
            if snap.get("op") == "alias":
                msg = (f'Forgotten: "{snap["alias"]}" no longer means {snap["name"]}.'
                       if nm.forget_alias(session, snap["kind"], snap["id"], snap["alias"])
                       else "I'd already forgotten that.")
            else:
                msg = nm.undo(session, snap)
            return self._say(session, text, msg, **kw)
        if ask.handler in ("name_pick", "name_merge"):
            t = text.strip().lower().rstrip(".!?")
            if ask.handler == "name_merge":
                yes = bool(re.match(r"^(?:y|yes|yeah|yep|yup|sure|ok|okay|do it|go ahead)\b", t))
                if not yes and not re.match(r"^(?:n|no|nope|nah|cancel|don'?t)\b", t):
                    return None
                if not yes:
                    return self._say(session, text, "Okay, nothing changed.", **kw)
                tg = nm.Target(a["kind"], a["id"], a["name"], True)
                snap = nm.merge(session, tg, a["twin"])
                if snap is None:
                    return self._say(session, text, "I can't merge those safely, so nothing changed.", **kw)
                twin_name = snap["twin_name"]
                msg = (f'Merged "{snap["old"]}" into {twin_name} ({len(snap["moved"])} '
                       f'note{"s" if len(snap["moved"]) != 1 else ""} moved).')
                if snap.get("remembered"):
                    msg += f' I\'ll remember "{snap["remembered"]}" means {twin_name}.'
                return self._undoable(session, text, msg + ' Say "undo" to split them again.',
                                      snap, **kw)
            ans = match_answer(ask, text)
            if ans is None:
                return None
            if ans.kind == "no" or ans.kind == "ambiguous":
                return self._say(session, text, "Okay, nothing changed.", **kw)
            cv = ask.candidates[ans.index or 0].value
            ent = {"person": nm.m.Person, "place": nm.m.Place}[cv["kind"]]
            row = session.get(ent, cv["id"])
            if row is None:
                return self._say(session, text, "That one is gone, so nothing changed.", **kw)
            nme = row.canonical_name if cv["kind"] == "person" else row.name
            tg = nm.Target(cv["kind"], cv["id"], nme, True)
            return self._do_rename(session, text, tg, a["name"],
                                   nm.last_targets(session, captured_at), **kw)
        # name_fix: yes / no / the name spelled out
        base = ask.original
        sp = parse_spelling(text)
        t = text.strip().lower().rstrip(".!?")
        if sp is not None:
            name = sp.name
        elif re.match(r"^(?:y|yes|yeah|yep|yup|sure|ok|okay|correct|right|that'?s right)\b", t):
            name = a["name"]
        elif re.match(r"^(?:n|no|nope|nah)\b", t):
            return self._handle_fresh(session, base, source=source, captured_at=captured_at,
                                      now=captured_at, confirmed=False, history=history)
        else:
            return None
        fixed = base[:a["start"]] + name + base[a["end"]:]
        ent = {"person": nm.m.Person, "place": nm.m.Place, "item": nm.m.Item}[a["kind"]]
        row = session.get(ent, a["id"])
        if row is not None and name.lower() == a["name"].lower():
            als = list(row.aliases or [])
            if a["heard"].lower() not in {x.lower() for x in als}:
                row.aliases = [*als, a["heard"]]      # remember: next time it is silent
            session.flush()
        res = self._handle_fresh(session, fixed, source=source, captured_at=captured_at,
                                 now=captured_at, confirmed=False, history=history)
        res.decision = f'heard "{a["heard"]}" as {name}'
        return res


def _and(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]
