"""The per-user File Explorer entry "Add key with Pushkey" (Windows only).

Writes under HKCU\\Software\\Classes so no administrator rights are needed. The
command the entry runs carries only the folder path, never a key value.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Optional

MENU_KEYS = {
    "folder": r"Software\Classes\Directory\shell\PushkeyAddKey",
    "background": r"Software\Classes\Directory\Background\shell\PushkeyAddKey",
}
PLACEHOLDERS = {"folder": "%1", "background": "%V"}
LABEL = "Add key with Pushkey"


def supported() -> bool:
    """True where the Explorer menu exists (Windows)."""
    return sys.platform == "win32"


def menu_command(placeholder: str, *, executable: str, script: Optional[str]) -> str:
    """The command line Explorer runs for one entry."""
    parts = [f'"{executable}"']
    if script is not None:
        parts.append(f'"{script}"')
    parts.append(f'add --here --popup --folder "{placeholder}"')
    return " ".join(parts)


def default_target() -> tuple[str, Optional[str], str]:
    """``(executable, script, icon)`` for this install: frozen exe, or python + pushkey_cli.py."""
    if getattr(sys, "frozen", False):
        return (sys.executable, None, f"{sys.executable},0")
    here = Path(__file__).resolve().parent
    ico = here / "pushkey.ico"
    icon = str(ico) if ico.exists() else sys.executable
    return (sys.executable, str(here / "pushkey_cli.py"), icon)


def in_worktree(path: str) -> bool:
    """True when a segment of ``path`` is ``.worktrees``."""
    return ".worktrees" in re.split(r"[\\/]+", path.lower())


class WinRegistry:
    """HKCU access; every key is joined under ``root`` (tests use a throwaway root)."""

    def __init__(self, root: str = ""):
        self.root = root

    def _path(self, key: str) -> str:
        return "\\".join(p for p in (self.root, key) if p)

    def set_value(self, key: str, name: str, value: str) -> None:
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self._path(key), 0, winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, value)

    def get_value(self, key: str, name: str) -> Optional[str]:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._path(key), 0, winreg.KEY_READ) as handle:
                value, _kind = winreg.QueryValueEx(handle, name)
        except FileNotFoundError:
            return None
        return value

    def delete_tree(self, key: str) -> bool:
        path = self._path(key)
        if len([part for part in path.split("\\") if part]) < 4:
            return False
        import winreg

        return self._delete(winreg, path)

    def _delete(self, winreg, path: str) -> bool:
        try:
            handle = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ | winreg.KEY_WRITE)
        except FileNotFoundError:
            return False
        with handle:
            while True:
                try:
                    child = winreg.EnumKey(handle, 0)
                except OSError:
                    break
                self._delete(winreg, path + "\\" + child)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        return True


def install(registry, *, executable: str, script: Optional[str], icon: str, force: bool = False) -> list[str]:
    """Write both menu entries; return the keys written."""
    if not force:
        for path in (script, executable):
            if path is not None and in_worktree(path):
                raise ValueError(
                    f"{path} is inside a .worktrees checkout that may be deleted; "
                    "install from the main checkout or pass --force"
                )
    written = []
    for which, key in MENU_KEYS.items():
        registry.set_value(key, "", LABEL)
        registry.set_value(key, "Icon", icon)
        registry.set_value(
            key + r"\command",
            "",
            menu_command(PLACEHOLDERS[which], executable=executable, script=script),
        )
        written.append(key)
    return written


def remove(registry) -> list[str]:
    """Delete both menu entries; return the keys removed."""
    return [key for key in MENU_KEYS.values() if registry.delete_tree(key)]


def status(registry) -> dict[str, Optional[str]]:
    """Each menu key mapped to the command it runs, or None when absent."""
    return {key: registry.get_value(key + r"\command", "") for key in MENU_KEYS.values()}
