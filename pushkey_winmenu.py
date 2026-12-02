"""The per-user File Explorer entry "Add key with Pushkey" (Windows only).

Writes under HKCU\\Software\\Classes so no administrator rights are needed. The
command the entry runs carries only the folder path, never a key value.
"""

from __future__ import annotations

import sys
from typing import Optional

MENU_KEYS = {
    "folder": r"Software\Classes\Directory\shell\PushkeyAddKey",
    "background": r"Software\Classes\Directory\Background\shell\PushkeyAddKey",
}
PLACEHOLDERS = {"folder": "%1", "background": "%V"}
LABEL = "Add key with Pushkey"


def supported() -> bool:
    """True where the Explorer menu exists (Windows)."""
    return False


def menu_command(placeholder: str, *, executable: str, script: Optional[str]) -> str:
    """The command line Explorer runs for one entry."""
    return ""


def default_target() -> tuple[str, Optional[str], str]:
    """``(executable, script, icon)`` for this install: frozen exe, or python + pushkey_cli.py."""
    return ("", None, "")


def in_worktree(path: str) -> bool:
    """True when a segment of ``path`` is ``.worktrees``."""
    return False


class WinRegistry:
    """HKCU access; every key is joined under ``root`` (tests use a throwaway root)."""

    def __init__(self, root: str = ""):
        self.root = root

    def set_value(self, key: str, name: str, value: str) -> None:
        return None

    def get_value(self, key: str, name: str) -> Optional[str]:
        return None

    def delete_tree(self, key: str) -> bool:
        return False


def install(registry, *, executable: str, script: Optional[str], icon: str, force: bool = False) -> list[str]:
    """Write both menu entries; return the keys written."""
    return []


def remove(registry) -> list[str]:
    """Delete both menu entries; return the keys removed."""
    return []


def status(registry) -> dict[str, Optional[str]]:
    """Each menu key mapped to the command it runs, or None when absent."""
    return {}
