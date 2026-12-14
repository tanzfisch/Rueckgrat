"""the chat log: each record ends with a newline, a packaged flet stderr (no fileno) uses the terminal. no window"""
import io
import logging
import sys
from pathlib import Path

import pytest

from rueckgrat_client.common.logger import ColorFormatter, LockedStreamHandler, console_stream


FMT = "%(levelname)s %(user_prefix)s%(message)s\n          %(pathname)s"


class NoFileno:
    """sys.stderr as dart_bridge._DartBridgeNativeWriter is in a packaged flet app"""
    def write(self, text):
        pass

    def flush(self):
        pass

    def isatty(self):
        return False

    def fileno(self):
        raise OSError("no fileno on native log writer")


def _record(msg="hello"):
    return logging.LogRecord("Rückgrat", logging.INFO, "/app/utils/config.py", 31, msg, None, None)


def test_a_record_has_a_newline_before_the_path_and_the_handler_ends_with_one():
    fmt = ColorFormatter(use_colors=False, fmt=FMT)
    text = fmt.format(_record("Reading config"))
    assert text.endswith("config.py:31")
    assert "\n          " in text
    assert text.count("\n") == 1
    stream = io.StringIO()
    handler = LockedStreamHandler(__import__("threading").Lock(), stream)
    handler.setFormatter(fmt)
    handler.emit(_record("Reading config"))
    out = stream.getvalue()
    assert out.endswith("\n")
    assert out.count("\n") == 2
    assert "Reading config" in out and "config.py:31" in out


def test_two_records_are_not_joined(monkeypatch):
    fmt = ColorFormatter(use_colors=False, fmt=FMT)
    stream = io.StringIO()
    handler = LockedStreamHandler(__import__("threading").Lock(), stream)
    handler.setFormatter(fmt)
    handler.emit(_record("first"))
    handler.emit(_record("second"))
    lines = stream.getvalue().splitlines()
    assert len(lines) == 4
    assert "first" in lines[0] and "second" in lines[2]


def test_a_real_stderr_is_kept(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert console_stream() is sys.stderr


def test_a_packaged_stderr_uses_the_terminal_when_there_is_one(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "stderr", NoFileno())
    tty = tmp_path / "tty"
    tty.write_text("")
    opened = []

    def fake_open(path, *args, **kwargs):
        opened.append(path)
        return tty.open("w", encoding="utf-8")

    monkeypatch.setattr("builtins.open", fake_open)
    stream = console_stream()
    try:
        assert opened == ["/dev/tty"]
        assert stream.name == str(tty)
    finally:
        stream.close()


def test_android_keeps_stderr_even_when_it_has_no_fileno(monkeypatch):
    monkeypatch.setattr(sys, "platform", "android")
    wrapper = NoFileno()
    monkeypatch.setattr(sys, "stderr", wrapper)
    assert console_stream() is wrapper


def test_without_a_terminal_device_it_falls_back_to_the_wrapper(monkeypatch):
    """Windows has no /dev/tty (and a GUI exe no console): the open fails and the wrapper stays"""
    monkeypatch.setattr(sys, "platform", "win32")
    wrapper = NoFileno()
    monkeypatch.setattr(sys, "stderr", wrapper)

    def no_tty(path, *args, **kwargs):
        raise FileNotFoundError(path)

    monkeypatch.setattr("builtins.open", no_tty)
    assert console_stream() is wrapper
