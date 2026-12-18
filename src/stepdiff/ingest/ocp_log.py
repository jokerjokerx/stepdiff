"""Silence OpenCascade's informational console chatter for one operation.

OpenCascade's STEP reader/writer printers emit progress and statistics lines
straight to C-level stdout (fd 1): ``Statistics on Transfer (Read)``,
``Step File Name``, ``Write Done`` ... They are neither captured by Python's
``sys.stdout`` nor affected by logging configuration, and they pollute CLI and
CI output.  The messenger's default printer filters by a gravity threshold
(``Message_Info`` by default), so raising that threshold to
``Message_Warning`` hides success/progress chatter while every genuine
warning, alarm and failure message is still printed.

The change is scoped to the operation via the context manager below and the
previous threshold is restored on exit, so importing ``stepdiff`` never
changes process-global OpenCascade state.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator


@contextlib.contextmanager
def quiet_ocp_success() -> Iterator[None]:
    """Temporarily suppress OCP printers' Trace/Info messages.

    Raises every messenger printer whose trace level is below
    ``Message_Warning`` to exactly ``Message_Warning`` and restores the old
    level afterwards.  If OCP is not importable or exposes an unexpected API,
    this is a no-op: silencing must never break ingestion.
    """
    saved: list[tuple[object, object]] = []
    try:
        from OCP.Message import Message, Message_Gravity

        # OCP's pybind11 enums expose equality/value but no ordering operators.
        warning = Message_Gravity.Message_Warning
        warning_lv = int(warning)
        messenger = Message.DefaultMessenger_s()
        printers = messenger.Printers()
        for i in range(1, printers.Length() + 1):
            printer = printers.Value(i)
            old = printer.GetTraceLevel()
            if int(old) < warning_lv:
                printer.SetTraceLevel(warning)
                saved.append((printer, old))
    except Exception:  # pragma: no cover - defensive: OCP missing or API drift
        for printer, old in reversed(saved):
            try:
                printer.SetTraceLevel(old)  # type: ignore[attr-defined]
            except Exception:
                pass
        saved = []
        yield
        return
    try:
        yield
    finally:
        for printer, old in reversed(saved):
            try:
                printer.SetTraceLevel(old)  # type: ignore[attr-defined]
            except Exception:  # pragma: no cover - defensive
                pass
