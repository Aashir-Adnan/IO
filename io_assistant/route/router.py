from __future__ import annotations

from io_assistant.backend.interface import Backend
from io_assistant.cache import digest, norm
from io_assistant.models_domain import Intent


class Router:
    """Classifier that routes utterances to intents via a backend.

    Treats empty/whitespace utterances as "unknown" without calling the model.
    With a route cache (cache.py) a repeated utterance in the same context
    skips the model; the key carries the model and prompt, "unknown" is never kept.
    """

    def __init__(self, backend: Backend, cache=None):
        from io_assistant.prompts import load_prompt
        self._backend = backend
        self._cache = cache
        self._salt = digest(getattr(backend, "_model", ""), load_prompt("route.txt"))

    def classify(self, utterance: str, *, context: str | None = None) -> Intent:
        """Classify an utterance into an intent.

        Args:
            utterance: The user input to classify.

        Returns:
            The classified intent ("store", "query", or "unknown").
        """
        if not utterance or not utterance.strip():
            return "unknown"
        key = (norm(utterance), digest(context or ""), self._salt)
        if self._cache is not None and (hit := self._cache.get(key)) is not None:
            return hit
        intent = self._backend.route(utterance, context=context)
        if self._cache is not None and intent != "unknown":
            self._cache.put(key, intent)
        return intent
