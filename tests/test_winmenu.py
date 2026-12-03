"""Explorer menu entry: registry writes, command quoting, secret safety."""

import sys
import uuid
from pathlib import Path

import pytest

import pushkey_cli as cli
import pushkey_winmenu
from pushkey_winmenu import (
    LABEL,
    MENU_KEYS,
    PLACEHOLDERS,
    WinRegistry,
    default_target,
    in_worktree,
    install,
    menu_command,
    remove,
    status,
    supported,
)


class FakeRegistry:
    """Same contract as WinRegistry, backed by a dict of (key, name) -> value."""

    def __init__(self):
        self.values = {}

    def set_value(self, key, name, value):
        self.values[(key, name)] = value

    def get_value(self, key, name):
        return self.values.get((key, name))

    def delete_tree(self, key):
        doomed = [k for k in self.values if k[0] == key or k[0].startswith(key + "\\")]
        for k in doomed:
            del self.values[k]
        return bool(doomed)


PY = r"C:\Py 3\python.exe"
SCRIPT = r"D:\My Projects\café\pushkey_cli.py"


def _install(reg, **kw):
    args = dict(executable=PY, script=SCRIPT, icon=r"C:\Py 3\python.exe")
    args.update(kw)
    return install(reg, **args)


def _error_of(fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - the test inspects the type
        return exc
    return None


def test_menu_command_quotes_paths():
    assert menu_command("%1", executable=PY, script=SCRIPT) == (
        r'"C:\Py 3\python.exe" "D:\My Projects\café\pushkey_cli.py" add --here --popup --folder "%1"'
    )


def test_menu_command_frozen_has_no_script():
    assert menu_command("%V", executable=r"C:\P\pushkey-cli.exe", script=None) == (
        r'"C:\P\pushkey-cli.exe" add --here --popup --folder "%V"'
    )


def test_install_writes_label_icon_and_command():
    reg = FakeRegistry()
    written = _install(reg)
    assert sorted(written) == sorted(MENU_KEYS.values())
    for which, key in MENU_KEYS.items():
        assert reg.get_value(key, "") == LABEL
        assert reg.get_value(key, "Icon") == r"C:\Py 3\python.exe"
        assert reg.get_value(key + r"\command", "") == menu_command(
            PLACEHOLDERS[which], executable=PY, script=SCRIPT
        )
    assert reg.get_value(MENU_KEYS["folder"] + r"\command", "").endswith('--folder "%1"')
    assert reg.get_value(MENU_KEYS["background"] + r"\command", "").endswith('--folder "%V"')


def test_install_refuses_worktree_without_force():
    reg = FakeRegistry()
    err = _error_of(lambda: _install(reg, script=r"D:\repo\.worktrees\feat\pushkey_cli.py"))
    assert isinstance(err, ValueError)
    assert "--force" in str(err)
    assert reg.values == {}


def test_install_refuses_worktree_executable_without_force():
    reg = FakeRegistry()
    err = _error_of(
        lambda: _install(reg, executable=r"D:\repo\.worktrees\feat\.venv\Scripts\python.exe")
    )
    assert isinstance(err, ValueError)
    assert "--force" in str(err)
    assert reg.values == {}


def test_install_worktree_with_force():
    reg = FakeRegistry()
    written = _install(reg, script=r"D:\repo\.worktrees\feat\pushkey_cli.py", force=True)
    assert sorted(written) == sorted(MENU_KEYS.values())
    assert reg.get_value(MENU_KEYS["folder"], "") == LABEL


def test_remove_deletes_both_and_status_reports_none():
    reg = FakeRegistry()
    _install(reg)
    assert all(v is not None for v in status(reg).values())
    assert sorted(remove(reg)) == sorted(MENU_KEYS.values())
    assert status(reg) == {key: None for key in MENU_KEYS.values()}
    assert reg.values == {}
    assert remove(reg) == []


def test_status_reports_the_command():
    reg = FakeRegistry()
    _install(reg)
    assert status(reg) == {
        MENU_KEYS["folder"]: menu_command("%1", executable=PY, script=SCRIPT),
        MENU_KEYS["background"]: menu_command("%V", executable=PY, script=SCRIPT),
    }


def test_no_registry_value_holds_a_secret():
    reg = FakeRegistry()
    _install(reg)
    assert reg.values
    for (key, name), value in reg.values.items():
        assert "sk-" not in value
        assert "=" not in value
        if key.endswith("command"):
            assert value.endswith('--folder "%1"') or value.endswith('--folder "%V"')
    commands = [v for (k, _), v in reg.values.items() if k.endswith("command")]
    assert len(commands) == 2
    assert sum(c.endswith('--folder "%1"') for c in commands) == 1
    assert sum(c.endswith('--folder "%V"') for c in commands) == 1


def test_in_worktree():
    assert in_worktree(r"D:\aware\bots\pushkey\.worktrees\add-key-here\pushkey_cli.py")
    assert in_worktree("D:/aware/bots/pushkey/.worktrees/x")
    assert not in_worktree(r"D:\aware\bots\pushkey\pushkey_cli.py")
    assert not in_worktree(r"D:\aware\my.worktrees\pushkey_cli.py")


def test_supported_matches_platform():
    assert supported() == (sys.platform == "win32")


def test_default_target_not_frozen(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    executable, script, icon = default_target()
    here = Path(pushkey_winmenu.__file__).resolve().parent
    assert executable == sys.executable
    assert script == str(here / "pushkey_cli.py")
    ico = here / "pushkey.ico"
    assert icon == (str(ico) if ico.exists() else sys.executable)


def test_default_target_frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert default_target() == (sys.executable, None, f"{sys.executable},0")


@pytest.mark.skipif(sys.platform != "win32", reason="real registry")
def test_real_registry_roundtrip():
    root = rf"Software\PushkeyTests\{uuid.uuid4().hex}"
    assert "Software\\Classes" not in root
    reg = WinRegistry(root=root)
    try:
        assert reg.get_value("Entry", "") is None
        reg.set_value("Entry", "", "Label")
        reg.set_value("Entry", "Icon", "a.ico")
        reg.set_value(r"Entry\command", "", 'run "%1"')
        assert reg.get_value("Entry", "") == "Label"
        assert reg.get_value("Entry", "Icon") == "a.ico"
        assert reg.get_value(r"Entry\command", "") == 'run "%1"'
        assert reg.get_value("Entry", "Missing") is None
        assert reg.get_value("Nope", "") is None
        assert reg.delete_tree("Entry") is True
        assert reg.get_value("Entry", "") is None
        assert reg.get_value(r"Entry\command", "") is None
        assert reg.delete_tree("Entry") is False
    finally:
        reg.delete_tree("Entry")
        _delete_test_roots(root)


def _delete_test_roots(root):
    """Remove the throwaway root and, when empty, its PushkeyTests parent (never under Classes)."""
    import winreg

    assert root.startswith("Software\\PushkeyTests\\")
    parent = "Software\\PushkeyTests"
    for path in (root, parent):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as handle:
                if winreg.QueryInfoKey(handle)[0] != 0:
                    continue
        except FileNotFoundError:
            continue
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)


@pytest.mark.skipif(sys.platform != "win32", reason="real registry")
def test_real_registry_roundtrip_leaves_no_parent_key():
    import winreg

    def parent_subkeys():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\PushkeyTests") as handle:
                return winreg.QueryInfoKey(handle)[0]
        except FileNotFoundError:
            return None

    test_real_registry_roundtrip()
    count = parent_subkeys()
    assert count is None or count > 0


class _ExplodingWinreg:
    """A stand-in winreg: any registry access fails the test."""

    HKEY_CURRENT_USER = 0
    KEY_READ = KEY_WRITE = KEY_SET_VALUE = REG_SZ = 0

    def __getattr__(self, name):
        raise AssertionError(f"winreg.{name} used")


@pytest.mark.parametrize(
    "root,key",
    [
        ("", ""),
        ("", "Software"),
        ("", r"Software\Classes"),
        ("", r"Software\Classes\Directory"),
        ("Software", ""),
        (r"Software\PushkeyTests", ""),
        (r"Software\PushkeyTests\abc", ""),
    ],
)
def test_delete_tree_refuses_short_paths(monkeypatch, root, key):
    monkeypatch.setitem(sys.modules, "winreg", _ExplodingWinreg())
    assert WinRegistry(root=root).delete_tree(key) is False


# ---- the `pushkey menu` command ------------------------------------------------


def _exit_code(call):
    try:
        call()
    except SystemExit as stop:
        return stop.code
    except Exception as exc:  # noqa: BLE001 - reported as a failed assertion by the caller
        return repr(exc)
    return 0


def _main(monkeypatch, *argv):
    monkeypatch.setattr(cli.sys, "argv", ["pushkey", *argv])
    return _exit_code(cli.main)


@pytest.fixture
def menu_env(monkeypatch):
    """A FakeRegistry behind `_menu_registry`, Windows support on, a fixed install target."""
    reg = FakeRegistry()
    monkeypatch.setattr(cli, "_menu_registry", lambda: reg)
    monkeypatch.setattr(pushkey_winmenu, "supported", lambda: True)
    monkeypatch.setattr(pushkey_winmenu, "default_target", lambda: (PY, SCRIPT, r"D:\My Projects\café\pushkey.ico"))
    monkeypatch.delattr(sys, "frozen", raising=False)
    return reg


def test_cli_menu_outside_windows(monkeypatch, capsys):
    reg = FakeRegistry()
    monkeypatch.setattr(cli, "_menu_registry", lambda: reg)
    monkeypatch.setattr(pushkey_winmenu, "supported", lambda: False)
    assert _main(monkeypatch, "menu", "status") == 2
    assert "The Explorer menu is Windows only." in capsys.readouterr().err
    assert reg.values == {}


def test_cli_menu_does_not_unlock(monkeypatch, menu_env):
    def fail(*args, **kwargs):
        raise AssertionError("asked for a password / opened the vault")

    monkeypatch.setattr(cli.getpass, "getpass", fail)
    monkeypatch.setattr(cli, "_open_vault", fail)
    monkeypatch.setenv("PUSHKEY_MASTER", "")
    assert _main(monkeypatch, "menu", "status") == 0
    assert _main(monkeypatch, "menu", "install") == 0
    assert _main(monkeypatch, "menu", "remove") == 0


def test_cli_menu_install_prints_keys_and_command(monkeypatch, menu_env, capsys):
    assert _main(monkeypatch, "menu", "install") == 0
    out = capsys.readouterr().out
    for key in MENU_KEYS.values():
        assert key in out
    assert menu_command("%1", executable=PY, script=SCRIPT) in out
    assert menu_command("%V", executable=PY, script=SCRIPT) in out
    assert "Smart App Control" not in out
    assert sorted(k[0] for k in menu_env.values if k[1] == "") == sorted(
        [*MENU_KEYS.values(), *(k + r"\command" for k in MENU_KEYS.values())]
    )


def test_cli_menu_install_frozen_warns_about_smart_app_control(monkeypatch, menu_env, capsys):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert _main(monkeypatch, "menu", "install") == 0
    out = capsys.readouterr().out
    assert out.count("Smart App Control") == 1


def test_cli_menu_install_from_worktree_needs_force(monkeypatch, menu_env, capsys):
    wt_script = r"D:\repo\.worktrees\feat\pushkey_cli.py"
    monkeypatch.setattr(pushkey_winmenu, "default_target", lambda: (PY, wt_script, PY))
    assert _main(monkeypatch, "menu", "install") == 2
    assert "--force" in capsys.readouterr().err
    assert menu_env.values == {}
    assert _main(monkeypatch, "menu", "install", "--force") == 0
    assert menu_env.get_value(MENU_KEYS["folder"], "") == LABEL


def test_cli_menu_status_then_remove(monkeypatch, menu_env, capsys):
    assert _main(monkeypatch, "menu", "status") == 0
    assert "not installed" in capsys.readouterr().out
    assert _main(monkeypatch, "menu", "install") == 0
    capsys.readouterr()
    assert _main(monkeypatch, "menu", "status") == 0
    out = capsys.readouterr().out
    assert "not installed" not in out
    assert menu_command("%1", executable=PY, script=SCRIPT) in out
    assert menu_command("%V", executable=PY, script=SCRIPT) in out
    assert _main(monkeypatch, "menu", "remove") == 0
    out = capsys.readouterr().out
    for key in MENU_KEYS.values():
        assert key in out
    assert menu_env.values == {}
    assert _main(monkeypatch, "menu", "status") == 0
    assert "not installed" in capsys.readouterr().out
    assert _main(monkeypatch, "menu", "remove") == 0
    assert "not installed" in capsys.readouterr().out


def test_cli_menu_install_rolls_back_when_a_write_fails(monkeypatch, menu_env, capsys):
    calls = []
    real_set = menu_env.set_value

    def flaky(key, name, value):
        calls.append((key, name))
        if len(calls) == 3:
            raise OSError("registry is locked")
        real_set(key, name, value)

    monkeypatch.setattr(menu_env, "set_value", flaky)
    assert _main(monkeypatch, "menu", "install") == 1
    err = capsys.readouterr().err
    assert "registry is locked" in err
    assert "pushkey menu install" in err  # tells the user the entry is gone and how to restore it
    assert menu_env.values == {}


def test_cli_menu_install_reports_both_errors_when_rollback_fails(monkeypatch, menu_env, capsys):
    def locked(key, name, value):
        raise OSError("registry is locked")

    def stuck(key):
        raise OSError("cannot delete key")

    monkeypatch.setattr(menu_env, "set_value", locked)
    monkeypatch.setattr(menu_env, "delete_tree", stuck)
    assert _main(monkeypatch, "menu", "install") == 1
    err = capsys.readouterr().err
    assert "registry is locked" in err
    assert "cannot delete key" in err


def test_menu_is_listed_for_completion_and_has_no_scope():
    assert "menu" in cli.CLI_COMMANDS
    assert "menu" not in cli._COMMAND_SCOPES
