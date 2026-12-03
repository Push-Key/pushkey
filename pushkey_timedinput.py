"""Timed console input for the Add-key-here popup window.

Reads keys one at a time from the Windows console, echoes nothing in hidden
mode, and gives up when no key arrives within the idle limit. ``_next_key`` is
the single place keys come from, so tests can feed keys without a console.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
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
    """True on Windows with a console on stdin."""
    if sys.platform != "win32":
        return False
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


NONCHAR = "\x00"  # a key with no character, such as an arrow key or F1

_KEY_EVENT = 1
_STD_INPUT_HANDLE = -10
_VK_MENU = 0x12
_MODIFIER_VKS = frozenset({0x10, 0x11, 0x12, 0x14, 0x5B, 0x5C, 0x90, 0x91})


class KEY_EVENT_RECORD(ctypes.Structure):
    _fields_ = [
        ("bKeyDown", ctypes.wintypes.BOOL),
        ("wRepeatCount", ctypes.wintypes.WORD),
        ("wVirtualKeyCode", ctypes.wintypes.WORD),
        ("wVirtualScanCode", ctypes.wintypes.WORD),
        ("uChar", ctypes.wintypes.WCHAR),
        ("dwControlKeyState", ctypes.wintypes.DWORD),
    ]


class _INPUT_RECORD_EVENT(ctypes.Union):
    _fields_ = [("KeyEvent", KEY_EVENT_RECORD), ("_padding", ctypes.c_byte * 16)]


class INPUT_RECORD(ctypes.Structure):
    _fields_ = [("EventType", ctypes.wintypes.WORD), ("Event", _INPUT_RECORD_EVENT)]


def _key_from_record(event_type: int, key_down: bool, vk: int, char: str) -> Optional[str]:
    """The key a console input record stands for, or None when it is not a key to act on.

    A key that types a character gives that character, so a typed 'à' is just
    'à'. A key that types nothing (arrow, function key) gives ``NONCHAR``.
    Modifier keys on their own, key releases and non-key events give None.
    ``wRepeatCount`` above 1 is ignored: the character is returned once.
    """
    if event_type != _KEY_EVENT:
        return None
    if key_down:
        if char != "\x00":
            return char
        if vk in _MODIFIER_VKS:
            return None
        return NONCHAR
    if vk == _VK_MENU and char != "\x00":
        return char
    return None


def _next_key(deadline: Optional[float]) -> Optional[str]:
    """The next key typed, or None once ``time.monotonic()`` passes ``deadline``.

    Reads console input records, so a key with a character and a key without
    one (``NONCHAR``) can never look alike.
    """
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.restype = ctypes.wintypes.HANDLE
    kernel32.GetStdHandle.argtypes = [ctypes.wintypes.DWORD]
    kernel32.GetNumberOfConsoleInputEvents.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(ctypes.wintypes.DWORD)]
    kernel32.ReadConsoleInputW.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(INPUT_RECORD),
        ctypes.wintypes.DWORD,
        ctypes.POINTER(ctypes.wintypes.DWORD),
    ]
    handle = kernel32.GetStdHandle(_STD_INPUT_HANDLE)
    while True:
        pending = ctypes.wintypes.DWORD(0)
        if not kernel32.GetNumberOfConsoleInputEvents(handle, ctypes.byref(pending)):
            raise ctypes.WinError(ctypes.get_last_error())
        if pending.value > 0:
            record = INPUT_RECORD()
            read = ctypes.wintypes.DWORD(0)
            if not kernel32.ReadConsoleInputW(handle, ctypes.byref(record), 1, ctypes.byref(read)):
                raise ctypes.WinError(ctypes.get_last_error())
            if read.value:
                key_event = record.Event.KeyEvent
                key = _key_from_record(
                    record.EventType, bool(key_event.bKeyDown), key_event.wVirtualKeyCode, key_event.uChar
                )
                if key is not None:
                    return key
            continue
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
        if key == NONCHAR:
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
    return _next_key(_deadline(timeout)) is not None
