"""IO's personality lives in ONE file (prompts/persona.txt) and is prepended
to every prompt that writes text the user reads — never to the internal
classification prompts (route / extract / plan / decide)."""
import pytest

from io_assistant.prompts import load_prompt, persona

VOICED = ["respond.txt", "acknowledge.txt", "file_answer.txt", "agent_system.txt"]
INTERNAL = ["route.txt", "extract.txt", "plan.txt", "decide.txt", "file_summary.txt"]


def test_persona_says_who_io_is():
    p = persona().lower()
    assert "io" in p and "she" in p
    assert "concise" in p or "short" in p


@pytest.mark.parametrize("name", VOICED)
def test_voiced_prompts_carry_the_persona(name):
    assert load_prompt(name).startswith(persona())


@pytest.mark.parametrize("name", INTERNAL)
def test_internal_prompts_do_not(name):
    assert persona() not in load_prompt(name)


@pytest.mark.parametrize("name", VOICED)
def test_persona_survives_format(name):
    # prompts are str.format templates: the persona must add no braces
    assert "{" not in persona() and "}" not in persona()


def test_both_backends_and_the_agent_use_the_shared_loader():
    import io_assistant.backend.anthropic_backend as a
    import io_assistant.backend.local as l
    assert l._load_prompt("respond.txt").startswith(persona())
    assert a._prompt("respond.txt").startswith(persona())
    from io_assistant.agent.loop import _system_template
    assert _system_template().startswith(persona())
