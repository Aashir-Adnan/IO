from __future__ import annotations

from datetime import datetime

from io_assistant.backend.interface import Backend
from io_assistant.models_domain import AnswerShape, ExtractionResult, Intent


class HybridBackend:
    def __init__(self, local: Backend, cloud: Backend):
        self._local = local
        self._cloud = cloud

    def agent_step(self, messages: list[dict], tools: list):
        # multi-step tool use is quality-sensitive: cloud, like extract/plan
        return self._cloud.agent_step(messages, tools)

    def route(self, utterance: str, *, context: str | None = None) -> Intent:
        return self._local.route(utterance, context=context)

    def extract(self, utterance: str, now: datetime, *, context: str | None = None) -> ExtractionResult:
        return self._cloud.extract(utterance, now, context=context)

    def split_message(self, text: str) -> list[str]:
        # rewriting parts (pronouns, shared context) is quality-sensitive
        # like extract: cloud
        return self._cloud.split_message(text)

    def plan(
        self, question: str, now: datetime, *, context: str | None = None
    ) -> dict:
        return self._cloud.plan(question, now, context=context)

    def propose_theme(self, request: str, planet: str, current: dict,
                      presets: list[str]) -> dict:
        # a cosmetic proposal, clamped in Python: the local model is plenty
        return self._local.propose_theme(request, planet, current, presets)

    def phrase(
        self, question: str, rows: list[dict], shape: AnswerShape,
        *, context: str | None = None,
    ) -> str:
        return self._cloud.phrase(question, rows, shape, context=context)

    def acknowledge(self, facts: str, *, context: str | None = None) -> str:
        return self._cloud.acknowledge(facts, context=context)

    def summarize_file(self, title: str, head_text: str, *,
                       mime: str | None = None) -> dict:
        return self._local.summarize_file(title, head_text, mime=mime)

    def answer_from_files(self, question: str, files: list[dict], shape: str,
                          *, context: str | None = None) -> str:
        return self._cloud.answer_from_files(question, files, shape, context=context)

    def compose_mail(self, instruction: str, *, to_name: str,
                     reply_to: dict | None) -> dict:
        return self._cloud.compose_mail(instruction, to_name=to_name, reply_to=reply_to)

    def summarize_mail(self, question: str, messages: list[dict]) -> str:
        return self._cloud.summarize_mail(question, messages)
