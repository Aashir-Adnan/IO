"""Offline face library: detect faces in indexed photos, group them per
person, name the groups, answer "photos of X". Local and deterministic — no
model call anywhere in this package (the language model is never involved),
and no face data ever leaves the device (see .claude/knowledge/faces.md)."""
