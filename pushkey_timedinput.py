"""Timed console input for the Add-key-here popup window.

Reads keys one at a time from the Windows console, echoes nothing in hidden
mode, and gives up when no key arrives within the idle limit. ``_next_key`` is
the single place keys come from, so tests can feed keys without a console.
"""

from __future__ import annotations

import sys
import time
from typing import Optional, TextIO


class InputTimeout(Exception):
    """No key arrived within ``seconds`` of the previous one."""

    def __init__(self, seconds: float):
        super().__init__(f"no input for {seconds} s")
        self.seconds = seconds


class InputCancelled(Exception):
    """Ctrl+C was pressed at a prompt."""


def available() -> bool:
    """True on Windows with ``msvcrt`` importable and a console on stdin."""
    if sys.platform != "win32":
        return False
    try:
        import msvcrt  # noqa: F401
    except ImportError:
        return False
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


def _next_key(deadline: Optional[float]) -> Optional[str]:
    """The next character typed, or None once ``time.monotonic()`` passes ``deadline``."""
    import msvcrt

    while True:
        if msvcrt.kbhit():
            return msvcrt.getwch()
        if deadline is not None and time.monotonic() >= deadline:
            return None
        time.sleep(0.05)


def _deadline(timeout: Optional[float]) -> Optional[float]:
    return None if timeout is None else time.monotonic() + timeout


def read_line(prompt: str, *, hidden: bool, timeout: Optional[float], stream: Optional[TextIO] = None) -> str:
    """Show ``prompt``, read keys until Enter and return the text typed."""
    out = stream if stream is not None else sys.stdout
    out.write(prompt)
    out.flush()
    chars: list[str] = []
    while True:
        key = _next_key(_deadline(timeout))
        if key is None:
            raise InputTimeout(timeout)
        if key in ("\r", "\n"):
            out.write("\n")
            out.flush()
            return "".join(chars)
        if key == "\x03":
            raise InputCancelled()
        if key in ("\x00", "\xe0"):
            if _next_key(_deadline(timeout)) is None:
                raise InputTimeout(timeout)
            continue
        if key == "\x08":
            if chars:
                chars.pop()
                if not hidden:
                    out.write("\b \b")
                    out.flush()
            continue
        chars.append(key)
        if not hidden:
            out.write(key)
            out.flush()


def flush_keys() -> int:
    """Discard the keys already waiting in the console buffer and return how many."""
    count = 0
    while _next_key(time.monotonic()) is not None:
        count += 1
    return count


def wait_any_key(timeout: Optional[float]) -> bool:
    """True if a key arrived before ``timeout`` seconds (None waits forever)."""
    key = _next_key(_deadline(timeout))
    if key is None:
        return False
    if key in ("\x00", "\xe0"):
        _next_key(_deadline(timeout))
    return True
