"""Redirected Windows output must not require an interactive UTF-8 console."""

import io
import sys

import pytest

from stepdiff import console_streams


@pytest.mark.parametrize(("setting", "expected"), [
    (None, "中文".encode("utf-8")),
    ("cp1252", br"\u4e2d\u6587"),
    ("cp1252:replace", b"??"),
])
def test_redirected_windows_output(monkeypatch, setting, expected):
    sinks = [io.BytesIO(), io.BytesIO()]
    streams = [io.TextIOWrapper(sink, encoding="cp1252",
               errors="replace" if setting == "cp1252:replace" else "strict") for sink in sinks]
    with monkeypatch.context() as env:
        env.setattr(sys, "platform", "win32")
        env.setattr(sys, "stdout", streams[0])
        env.setattr(sys, "stderr", streams[1])
        if setting is None:
            env.delenv("PYTHONIOENCODING", raising=False)
        else:
            env.setenv("PYTHONIOENCODING", setting)
        console_streams.configure_windows_pipes()
    for stream, sink in zip(streams, sinks):
        stream.write("中文")
        stream.flush()
        assert sink.getvalue() == expected


@pytest.mark.parametrize(("platform", "isatty", "setting"),
                         [("win32", True, ""), ("linux", False, ""), ("win32", False, "cp1252:strict")])
def test_leave_terminal_non_windows_and_explicit_errors_unchanged(monkeypatch, platform, isatty, setting):
    class Stream(io.TextIOWrapper):
        def isatty(self):
            return isatty

    stream = Stream(io.BytesIO(), encoding="cp1252", errors="strict")
    with monkeypatch.context() as env:
        env.setattr(sys, "platform", platform)
        env.setattr(sys, "stdout", stream)
        env.setattr(sys, "stderr", stream)
        env.setenv("PYTHONIOENCODING", setting)
        console_streams.configure_windows_pipes()
    assert (stream.encoding, stream.errors) == ("cp1252", "strict")
