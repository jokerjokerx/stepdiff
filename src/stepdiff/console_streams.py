"""Make redirected Windows CLI output useful without changing console settings."""

import io
import os
import sys


def configure_windows_pipes() -> None:
    """Use UTF-8 for default Windows pipes; preserve terminal and user settings."""
    if sys.platform != "win32":
        return

    encoding, _, errors = os.environ.get("PYTHONIOENCODING", "").partition(":")
    for stream in (sys.stdout, sys.stderr):
        if not isinstance(stream, io.TextIOWrapper) or stream.isatty():
            continue
        if not encoding:
            # Windows uses the legacy ANSI code page for redirected streams,
            # which cannot represent the CLI's Chinese help on some locales.
            stream.reconfigure(encoding="utf-8", errors=stream.errors)
        elif not errors and stream.errors == "strict":
            # Keep the requested codec; unrepresentable characters must not
            # abort a command. An explicit error handler is never changed.
            stream.reconfigure(errors="backslashreplace")
