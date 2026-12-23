import importlib.util

from io_assistant.backend.factory import build_backend
from io_assistant.backend.local import LocalBackend


def test_local(config):
    assert isinstance(build_backend(config), LocalBackend)


def test_no_cloud_backend_ships():
    """IO only runs local models: the Anthropic and hybrid backends are gone,
    and the anthropic SDK is not a dependency."""
    for mod in ("io_assistant.backend.anthropic_backend", "io_assistant.backend.hybrid"):
        assert importlib.util.find_spec(mod) is None, mod
    from io_assistant.agent import wire
    assert not any("anthropic" in n for n in dir(wire))


def test_anthropic_sdk_is_not_a_dependency():
    import tomllib
    from pathlib import Path
    deps = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    assert not any(d.startswith("anthropic") for d in deps["project"]["dependencies"])
