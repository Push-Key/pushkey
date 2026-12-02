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
    return False


def _next_key(deadline: Optional[float]) -> Optional[str]:
    """The next character typed, or None once ``time.monotonic()`` passes ``deadline``."""
    return None


def read_line(prompt: str, *, hidden: bool, timeout: Optional[float], stream: Optional[TextIO] = None) -> str:
    """Show ``prompt``, read keys until Enter and return the text typed."""
    return ""


def wait_any_key(timeout: Optional[float]) -> bool:
    """True if a key arrived before ``timeout`` seconds (None waits forever)."""
    return False
