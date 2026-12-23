"""Desktop window backend choice on Linux: GTK (system PyGObject) when it can
load, else Qt (the pywebview[qt] wheels IO installs on Linux). Never left to
pywebview's own probe, which logs a GTK traceback first."""
from __future__ import annotations

from io_assistant.service import runner


def test_linux_prefers_gtk_when_gi_is_importable(monkeypatch):
    monkeypatch.setattr(runner.sys, "platform", "linux")
    monkeypatch.setattr(runner, "_has_module", lambda name: name == "gi")
    assert runner._gui() == "gtk"


def test_linux_falls_back_to_qt_without_gi(monkeypatch):
    monkeypatch.setattr(runner.sys, "platform", "linux")
    monkeypatch.setattr(runner, "_has_module", lambda name: name == "qtpy")
    assert runner._gui() == "qt"


def test_other_platforms_let_pywebview_choose(monkeypatch):
    monkeypatch.setattr(runner.sys, "platform", "win32")
    assert runner._gui() is None


def test_qt_app_prepared_before_pywebview_still_loads_its_qt_backend():
    # Regression: creating the QApplication before QtWebEngineWidgets was
    # imported made pywebview's Qt backend fail to load ("must be imported
    # before a QCoreApplication instance is created"). Offscreen, own process.
    import os
    import subprocess
    import sys

    import pytest

    if not sys.platform.startswith("linux") or not runner._has_module("qtpy"):
        pytest.skip("Linux Qt backend only")
    code = ("from io_assistant.service import runner\n"
            "runner._prepare_qt()\n"
            "import webview.platforms.qt\n"
            "from qtpy.QtWidgets import QApplication\n"
            "print(QApplication.instance().desktopFileName())\n")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip() == "io"


def test_dialog_types_for_the_plus_menu():
    from io_assistant.service.runner import dialog_types
    assert "*.png" in dialog_types("image")[0] and "*.pdf" not in dialog_types("image")[0]
    assert dialog_types("file") == ("All files (*.*)",)
