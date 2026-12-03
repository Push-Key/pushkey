"""`pushkey add --here --popup`: the Explorer window (idle limit, 3 password tries, closing
countdown, pause on error or cancel).

Keys come from a fake `pushkey_timedinput._next_key` (characters, and `None` for "the idle
limit passed"); `wait_any_key` is a recorder. `builtins.input` and `getpass.getpass` raise
under test, so a plain prompt under --popup is a failed assertion, and a key feed that runs
out raises too. Nothing reads the real console. Keys carry dummy values.
"""
import hashlib
import subprocess
import time

import pytest

import pushkey_cli as cli
import pushkey_connect as pc
import pushkey_crypto
import pushkey_tiers
import pushkey_timedinput as td
from pushkey_crypto import generate_recovery_code
from pushkey_vault import load_config, load_vault, save_vault

PASSWORD = "cli-popup-password"
OLD = "old-secret-value"
SECRET = "sk-test-1"
CLOSE = "Press any key to close."
NAME = "OPENAI_API_KEY"
NEW = "new-val"


def _entry(**extra):
    entry = {
        "value": "dummy-value", "created": "2026-01-01", "rotated": None,
        "provider": "Unknown", "env": "dev", "projects": [], "connections": [], "notes": "",
    }
    entry.update(extra)
    return entry


class _World:
    """A V3 vault with EXISTING (a dummy secret) and one registered project folder."""

    def __init__(self, root):
        self.folder = root / "acme-web"
        self.folder.mkdir()
        self.project, _ = pc.register_project(str(self.folder))
        save_vault({"EXISTING": _entry(value=OLD)}, PASSWORD, recovery_code=generate_recovery_code())

    def disk(self):
        loaded, _ = load_vault(PASSWORD)
        return loaded

    def read(self, relpath=".env"):
        path = self.folder / relpath
        return path.read_text(encoding="utf-8") if path.exists() else None


class _Buffered(str):
    """A key already sitting in the console buffer: a poll (`flush_keys`) can take it."""


class _Keys:
    """The keys the console delivers; `None` stands for an idle limit that passed.

    Keys from `type` arrive only when a read waits for them. Keys from `buffered` or the
    second argument of `paste` are already in the console buffer, so a poll (a deadline that
    has passed, which is how `flush_keys` reads) takes them too.
    """

    def __init__(self):
        self.queue = []
        self.deadlines = []
        self.starved = False

    def type(self, *texts):
        for text in texts:
            self.queue.extend(text)

    def buffered(self, text):
        self.queue.extend(_Buffered(char) for char in text)

    def paste(self, typed, extra):
        self.type(typed)
        self.buffered(extra)

    def idle(self):
        self.queue.append(None)

    def next(self, deadline):
        if deadline is not None and deadline <= time.monotonic():
            if self.queue and isinstance(self.queue[0], _Buffered):
                return str(self.queue.pop(0))
            return None
        self.deadlines.append(deadline)
        if not self.queue:
            self.starved = True
            raise AssertionError("the key feed ran out")
        return self.queue.pop(0)


class _Waits:
    """Recorder for `wait_any_key`: the timeouts it was called with; answers come from `answers`."""

    def __init__(self):
        self.answers = []
        self.seen = []

    def __call__(self, timeout):
        self.seen.append(timeout)
        answer = self.answers.pop(0) if self.answers else True
        if isinstance(answer, BaseException):
            raise answer
        return answer


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("PUSHKEY_MASTER", PASSWORD)
    monkeypatch.delenv("PUSHKEY_AGENT_TOKEN", raising=False)
    monkeypatch.setattr(
        pushkey_crypto, "_derive_key_argon2",  # gitleaks:allow
        lambda password, salt: hashlib.sha256(salt + password.encode()).digest(),
    )
    monkeypatch.setattr(pushkey_tiers, "current_tier", lambda: "team")
    monkeypatch.setattr(cli, "_stdin_is_interactive", lambda: True)

    def plain(prompt=""):
        raise AssertionError("a plain prompt was used under --popup")

    def console(deadline):
        raise AssertionError("the real console was read")

    monkeypatch.setattr("builtins.input", plain)
    monkeypatch.setattr(cli.getpass, "getpass", plain)
    monkeypatch.setattr(td, "_next_key", console)


@pytest.fixture
def world(tmp_path):
    return _World(tmp_path)


@pytest.fixture
def keys(monkeypatch):
    feed = _Keys()
    monkeypatch.setattr(td, "available", lambda: True)
    monkeypatch.setattr(td, "_next_key", feed.next)
    return feed


@pytest.fixture
def waits(monkeypatch):
    recorder = _Waits()
    monkeypatch.setattr(td, "wait_any_key", recorder)
    return recorder


def _exit_code(call):
    """The SystemExit code of `call`, 0 when it returns, `repr(exc)` for any other exception."""
    try:
        call()
    except SystemExit as stop:
        return stop.code
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - reported as a failed assertion by the caller
        return repr(exc)
    return 0


def _popup(monkeypatch, folder, *extra):
    monkeypatch.setattr(
        cli.sys, "argv", ["pushkey", "add", "--here", "--popup", "--folder", str(folder), *extra]
    )
    return _exit_code(cli.main)


def _text(capsys):
    captured = capsys.readouterr()
    return captured.out + captured.err


def _fake_add_here(monkeypatch, outcome):
    """Replace `_add_here` by one that records `cli._PROMPTS` and then returns or raises `outcome`."""
    during = []

    def fake(args, vault, password, vault_key, scopes):
        during.append(cli._PROMPTS)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(cli, "_add_here", fake)
    return during


# -- the closing countdown ---------------------------------------------------------------


def test_popup_success_counts_down_and_exits_0(world, monkeypatch, capsys, keys, waits):
    (world.folder / ".env.example").write_text("OPENAI_API_KEY=\n", encoding="utf-8")
    keys.type("1\r", SECRET + "\r", "y\r")
    waits.answers = [False]

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert "Closing in 5 s. Press any key to keep it open." in out
    assert waits.seen == [5]
    assert f"OPENAI_API_KEY={SECRET}" in (world.read() or "")
    assert "OPENAI_API_KEY" in world.disk()
    assert not keys.starved


def test_popup_key_during_countdown_then_waits(world, monkeypatch, capsys, keys, waits):
    keys.type("MY_TOKEN\r", SECRET + "\r", "y\r")
    waits.answers = [True, True]

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert waits.seen == [5, None]
    assert "Closing in 5 s. Press any key to keep it open." in out
    assert CLOSE in out
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")


# -- the idle limit ------------------------------------------------------------------------


def test_popup_timeout_saves_nothing_and_does_not_wait(world, monkeypatch, capsys, keys, waits):
    before = world.disk()
    keys.idle()

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 1
    assert "\nNo input for 120 s. Nothing was saved. Closing.\n" in out
    assert waits.seen == []
    assert world.disk() == before
    assert world.read() is None


def test_popup_idle_timeout_option(world, monkeypatch, capsys, keys, waits):
    keys.idle()

    code = _popup(monkeypatch, world.folder, "--idle-timeout", "5")

    out = capsys.readouterr().out
    assert code == 1
    assert "No input for 5 s. Nothing was saved. Closing." in out
    assert "5.0" not in out
    assert keys.deadlines
    assert all(deadline - time.monotonic() <= 5.5 for deadline in keys.deadlines)
    assert waits.seen == []


def test_popup_timeout_prints_a_fractional_limit_as_is(world, monkeypatch, capsys, keys, waits):
    _fake_add_here(monkeypatch, td.InputTimeout(2.5))

    code = _popup(monkeypatch, world.folder)

    assert code == 1
    assert "No input for 2.5 s. Nothing was saved. Closing." in capsys.readouterr().out
    assert waits.seen == []


def test_popup_timeout_at_the_value_prompt_saves_nothing(world, monkeypatch, capsys, keys, waits):
    before = world.disk()
    keys.type("MY_TOKEN\r")
    keys.idle()

    code = _popup(monkeypatch, world.folder)

    assert code == 1
    assert "No input for 120 s. Nothing was saved. Closing." in capsys.readouterr().out
    assert world.disk() == before
    assert world.read() is None
    assert waits.seen == []


# -- cancel and errors ---------------------------------------------------------------------


def test_popup_ctrl_c_saves_nothing(world, monkeypatch, capsys, keys, waits):
    before = world.disk()
    keys.type("MY_TOKEN\r", "\x03")

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 1
    assert "Cancelled." in out
    assert CLOSE in out
    assert waits.seen == [None]
    assert world.disk() == before
    assert world.read() is None


def test_popup_keyboard_interrupt_is_a_cancel(world, monkeypatch, capsys, keys, waits):
    _fake_add_here(monkeypatch, KeyboardInterrupt())

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 1
    assert "Cancelled." in out
    assert CLOSE in out
    assert waits.seen == [None]


def test_popup_error_pauses(world, monkeypatch, capsys, keys, waits):
    subprocess.run(["git", "init"], cwd=world.folder, check=True, capture_output=True)
    (world.folder / ".env").write_text("OTHER=1\n", encoding="utf-8")
    subprocess.run(["git", "add", ".env"], cwd=world.folder, check=True, capture_output=True)
    keys.type("MY_TOKEN\r", SECRET + "\r", "y\r")

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code not in (0, None)
    assert CLOSE in out
    assert waits.seen == [None]
    assert "Closing in 5 s." not in out
    assert "MY_TOKEN" not in world.disk()


def test_popup_name_already_in_the_vault_pauses_with_a_failure(world, monkeypatch, capsys, keys, waits):
    keys.type("EXISTING\r4\r")  # Task 4: the saved name offers four choices; 4 cancels

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code not in (0, None)
    assert "EXISTING is already in the vault." in out
    assert "Cancelled." in out
    assert CLOSE in out
    assert waits.seen == [None]
    assert "Closing in 5 s." not in out


def test_popup_unexpected_exception_pauses(world, monkeypatch, capsys, keys, waits):
    _fake_add_here(monkeypatch, RuntimeError("boom"))

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code == 1
    assert "Error: RuntimeError" in out
    assert "boom" not in out
    assert CLOSE in out
    assert waits.seen == [None]


def test_popup_unexpected_error_never_prints_its_message(world, monkeypatch, capsys, keys, waits):
    _fake_add_here(monkeypatch, RuntimeError("sk-leak-123"))

    code = _popup(monkeypatch, world.folder)

    captured = capsys.readouterr()
    assert code == 1
    assert "sk-leak-123" not in captured.out
    assert "sk-leak-123" not in captured.err
    assert "Error: RuntimeError" in captured.out + captured.err
    assert CLOSE in captured.out
    assert waits.seen == [None]


def test_popup_os_error_shows_the_reason_and_file_but_not_the_args(world, monkeypatch, capsys, keys, waits):
    _fake_add_here(monkeypatch, PermissionError(13, "Permission denied", "C:/proj/.env"))

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code == 1
    assert "Error: PermissionError" in out
    assert "Permission denied" in out
    assert "C:/proj/.env" in out
    assert CLOSE in out


# -- keys typed while the window was busy, pasted extras ------------------------------------


def test_popup_buffered_key_does_not_close_the_error_pause(world, monkeypatch, capsys, keys):
    _fake_add_here(monkeypatch, RuntimeError("boom"))
    keys.buffered("q")
    keys.type("z")

    code = _popup(monkeypatch, world.folder)

    assert code == 1
    assert keys.queue == []
    assert CLOSE in capsys.readouterr().out


def test_popup_buffered_key_does_not_close_the_countdown(world, monkeypatch, capsys, keys):
    keys.type("MY_TOKEN\r", SECRET + "\r", "y\r")
    keys.buffered("q")
    keys.idle()

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert "Closing in 5 s. Press any key to keep it open." in out
    assert CLOSE not in out
    assert keys.queue == []


def test_popup_pasted_extra_lines_at_the_value_prompt_are_discarded(world, monkeypatch, capsys, keys, waits):
    keys.type("MY_TOKEN\r")
    keys.paste(SECRET + "\r", "def\r")
    keys.type("y\r")
    waits.answers = [False]

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code == 0
    assert "Extra pasted text was discarded." in out
    assert "def" not in out
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")
    assert not keys.starved


def test_popup_no_extra_pasted_message_when_nothing_was_left_over(world, monkeypatch, capsys, keys, waits):
    keys.type("MY_TOKEN\r", SECRET + "\r", "y\r")
    waits.answers = [False]

    code = _popup(monkeypatch, world.folder)

    assert code == 0
    assert "Extra pasted text" not in _text(capsys)


# -- Ctrl+C while counting down or paused ---------------------------------------------------


def test_popup_ctrl_c_during_the_countdown_after_a_save_exits_0(world, monkeypatch, capsys, keys, waits):
    keys.type("MY_TOKEN\r", SECRET + "\r", "y\r")
    waits.answers = [KeyboardInterrupt()]

    code = _popup(monkeypatch, world.folder)

    assert code == 0
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")


def test_popup_ctrl_c_in_the_pause_after_a_save_exits_0(world, monkeypatch, capsys, keys, waits):
    keys.type("MY_TOKEN\r", SECRET + "\r", "y\r")
    waits.answers = [True, KeyboardInterrupt()]

    code = _popup(monkeypatch, world.folder)

    assert code == 0
    assert waits.seen == [5, None]


def test_popup_ctrl_c_in_the_error_pause_keeps_the_failing_code(world, monkeypatch, capsys, keys, waits):
    _fake_add_here(monkeypatch, RuntimeError("boom"))
    waits.answers = [KeyboardInterrupt()]

    code = _popup(monkeypatch, world.folder)

    assert code == 1


@pytest.mark.parametrize("outcome", [False, None])
def test_popup_not_saved_result_pauses_and_exits_1(world, monkeypatch, capsys, keys, waits, outcome):
    _fake_add_here(monkeypatch, outcome)

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 1
    assert CLOSE in out
    assert waits.seen == [None]
    assert "Closing in 5 s." not in out


@pytest.mark.parametrize("raised, expected", [(0, 1), (None, 1), (2, 2), (10, 10)])
def test_popup_system_exit_pauses_and_keeps_a_failing_code(
    world, monkeypatch, capsys, keys, waits, raised, expected
):
    _fake_add_here(monkeypatch, SystemExit(raised))

    code = _popup(monkeypatch, world.folder)

    assert code == expected
    assert CLOSE in capsys.readouterr().out
    assert waits.seen == [None]


# -- the master password -------------------------------------------------------------------


def test_popup_wrong_password_retries(world, monkeypatch, capsys, keys, waits):
    monkeypatch.delenv("PUSHKEY_MASTER")
    keys.type("wrong-one\r", "wrong-two\r", PASSWORD + "\r")
    keys.type("MY_TOKEN\r", SECRET + "\r", "y\r")
    waits.answers = [False]

    code = _popup(monkeypatch, world.folder)

    captured = capsys.readouterr()
    out = captured.out
    assert code == 0
    assert out.count("Wrong master password. Try again.") == 2
    assert "Master password: " in out
    for typed in ("wrong-one", "wrong-two", PASSWORD):
        assert typed not in captured.out
        assert typed not in captured.err
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")


def test_popup_wrong_password_three_times(world, monkeypatch, capsys, keys, waits):
    monkeypatch.delenv("PUSHKEY_MASTER")
    keys.type("wrong-one\r", "wrong-two\r", "wrong-three\r")

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code == cli.EXIT_AUTH
    assert out.count("Wrong master password. Try again.") == 2
    assert "Error: wrong master password" in out
    assert CLOSE in out
    assert waits.seen == [None]
    assert not keys.starved


def test_popup_wrong_master_from_the_environment_is_not_retried(
    world, monkeypatch, capsys, keys, waits
):
    monkeypatch.setenv("PUSHKEY_MASTER", "not-the-password")

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code == cli.EXIT_AUTH
    assert "Try again" not in out
    assert CLOSE in out
    assert waits.seen == [None]
    assert not keys.starved


def test_wrong_password_without_popup_is_asked_once(world, monkeypatch, capsys):
    monkeypatch.delenv("PUSHKEY_MASTER")
    asked = []
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": asked.append(prompt) or "wrong-one")
    monkeypatch.setattr(cli.sys, "argv", ["pushkey", "list"])

    code = _exit_code(cli.main)

    assert code == cli.EXIT_AUTH
    assert asked == ["Master password: "]
    assert "Try again" not in _text(capsys)


# -- no console, secrecy, isolation --------------------------------------------------------


def test_popup_without_console_runs_plain(world, monkeypatch, capsys):
    monkeypatch.setattr(td, "available", lambda: False)
    answers = iter(["MY_TOKEN", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": SECRET)
    waits = _Waits()
    monkeypatch.setattr(td, "wait_any_key", waits)
    monkeypatch.setattr(
        cli.sys, "argv", ["pushkey", "add", "--here", "--popup", "--folder", str(world.folder)]
    )
    returned = []

    code = _exit_code(lambda: returned.append(cli.main()))

    out = capsys.readouterr().out
    assert code == 0
    assert "--popup needs a Windows console; running without timers." in out
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")
    assert returned == [None]
    assert waits.seen == []


def test_popup_never_prints_the_value(world, monkeypatch, capsys, keys, waits):
    value = "zq-hidden-value-77"
    keys.type("MY_TOKEN\r", value + "\r", "y\r")
    waits.answers = [False]

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code == 0
    assert "Closing in 5 s." in out
    assert value not in out
    assert PASSWORD not in out
    assert f"MY_TOKEN={value}" in (world.read() or "")


def test_popup_prompts_are_timed_during_the_run_and_restored_after_an_error(
    world, monkeypatch, keys, waits
):
    before = cli._PROMPTS
    during = _fake_add_here(monkeypatch, RuntimeError("boom"))

    _popup(monkeypatch, world.folder)

    assert type(during[0]).__name__ == "_TimedPrompts"
    assert getattr(during[0], "timeout", None) == 120
    assert cli._PROMPTS is before


def test_popup_prompts_are_restored_after_a_timeout(world, monkeypatch, capsys, keys, waits):
    before = cli._PROMPTS
    keys.idle()

    code = _popup(monkeypatch, world.folder, "--idle-timeout", "7")

    assert code == 1
    assert "No input for 7 s." in capsys.readouterr().out
    assert cli._PROMPTS is before


# -- final fix B (R20): a save that left something undone pauses instead of counting down ----


def _git(folder, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=folder, check=True, capture_output=True,
    )


def _connected_elsewhere(world, tracked=False):
    """A second registered folder whose .env holds NAME (OLD), connected to the vault key NAME."""
    other = world.folder.parent / "other-web"
    other.mkdir()
    path, _ = pc.register_project(str(other))
    (other / ".env").write_text(f"{NAME}={OLD}\n", encoding="utf-8")
    if tracked:
        _git(other, "init")
        _git(other, "add", "-f", ".env")
        _git(other, "commit", "-m", "x")
    vault, vault_key = load_vault(PASSWORD)
    vault[NAME] = _entry(
        value=OLD, projects=[path],
        connections=[{"project": path, "file": ".env", "var": NAME, "added": "2026-01-01T00:00:00"}],
    )
    save_vault(vault, PASSWORD, vault_key=vault_key)
    return other


def _warn_on_connect(monkeypatch):
    """Every real connect still writes, but its result carries a warning."""
    real = pc.connect

    def connect(**kwargs):
        result = real(**kwargs)
        result.warning = "last_error_not_recorded"
        return result

    monkeypatch.setattr(pc, "connect", connect)


def test_popup_saved_with_warnings_result_pauses_and_exits_0(world, monkeypatch, capsys, keys, waits):
    _fake_add_here(monkeypatch, cli._SAVED_WITH_WARNINGS)

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert CLOSE in out
    assert waits.seen == [None]
    assert "Closing in 5 s." not in out


def test_popup_connect_warning_after_a_write_pauses_with_exit_0(world, monkeypatch, capsys, keys, waits):
    _warn_on_connect(monkeypatch)
    keys.type("MY_TOKEN\r", SECRET + "\r", "y\r")

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code == 0
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")
    assert "last_error_not_recorded" in out
    assert CLOSE in out
    assert waits.seen == [None]
    assert "Closing in 5 s." not in out


def test_popup_replace_with_a_file_the_sync_cannot_write_pauses_with_exit_0(world, monkeypatch, capsys, keys, waits):
    other = _connected_elsewhere(world, tracked=True)
    keys.type(NAME + "\r", "2\r", NEW + "\r", "y\r")

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code == 0
    assert "Not updated: other-web .env (file_tracked_by_git)" in out
    assert f"{NAME}={NEW}" in (world.read() or "").splitlines()
    assert (other / ".env").read_text(encoding="utf-8") == f"{NAME}={OLD}\n"
    assert CLOSE in out
    assert waits.seen == [None]
    assert "Closing in 5 s." not in out


def test_popup_replace_whose_sync_raises_pauses_with_exit_0(world, monkeypatch, capsys, keys, waits):
    _connected_elsewhere(world)

    def boom(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(pc, "sync", boom)
    keys.type(NAME + "\r", "2\r", NEW + "\r", "y\r")

    code = _popup(monkeypatch, world.folder)

    out = _text(capsys)
    assert code == 0
    assert "was rotated but its connected files were not updated (RuntimeError)" in out
    assert f"{NAME}={NEW}" in (world.read() or "").splitlines()
    assert CLOSE in out
    assert waits.seen == [None]
    assert "Closing in 5 s." not in out


def test_popup_replace_that_updates_every_file_still_counts_down(world, monkeypatch, capsys, keys, waits):
    other = _connected_elsewhere(world)
    keys.type(NAME + "\r", "2\r", NEW + "\r", "y\r")
    waits.answers = [False]

    code = _popup(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert "Closing in 5 s. Press any key to keep it open." in out
    assert waits.seen == [5]
    assert f"{NAME}={NEW}" in (other / ".env").read_text(encoding="utf-8").splitlines()
    assert f"{NAME}={NEW}" in (world.read() or "").splitlines()


# -- final fix B (R21): a folder registered in this run is unregistered when nothing is saved --


def _new_folder(world, name="newproj"):
    folder = world.folder.parent / name
    folder.mkdir()
    return folder


def _is_registered(folder):
    return pc.nearest_registered(load_config(), str(folder)) is not None


def test_popup_free_plan_full_says_so_before_the_password_and_pauses(world, monkeypatch, capsys, keys, waits):
    folder = _new_folder(world)
    monkeypatch.setattr(pushkey_tiers, "current_tier", lambda: "free")
    monkeypatch.delenv("PUSHKEY_MASTER")

    code = _popup(monkeypatch, folder)

    out = _text(capsys)
    assert code == cli.EXIT_USAGE
    assert not keys.starved  # no prompt read a key: no register question, no password
    assert 'Your free plan allows 1 project, and "acme-web" is registered already.' in out
    assert f'pushkey project remove "{world.project}"' in out
    assert CLOSE in out
    assert waits.seen == [None]  # the window stays open until a key press
    assert not _is_registered(folder)


def test_popup_timeout_after_registering_leaves_the_folder_unregistered(world, monkeypatch, capsys, keys, waits):
    folder = _new_folder(world)
    keys.type("\r")
    keys.idle()

    code = _popup(monkeypatch, folder)

    out = capsys.readouterr().out
    assert code == 1
    assert "No input for 120 s. Nothing was saved. Closing." in out
    assert not _is_registered(folder)
    assert _is_registered(world.folder)
    assert waits.seen == []


def test_popup_cancel_after_registering_leaves_the_folder_unregistered(world, monkeypatch, capsys, keys, waits):
    folder = _new_folder(world)
    keys.type("\r", "EXISTING\r", "4\r")

    code = _popup(monkeypatch, folder)

    out = _text(capsys)
    assert code == 1
    assert "EXISTING is already in the vault." in out
    assert "Cancelled." in out
    assert CLOSE in out
    assert not _is_registered(folder)


def test_popup_error_exit_after_registering_leaves_the_folder_unregistered(world, monkeypatch, capsys, keys, waits):
    folder = _new_folder(world)
    keys.type("\r", "MY_TOKEN\r", "\r")

    code = _popup(monkeypatch, folder)

    out = _text(capsys)
    assert code == cli.EXIT_USAGE
    assert "the value cannot be empty" in out
    assert CLOSE in out
    assert not _is_registered(folder)
    assert "MY_TOKEN" not in world.disk()


def test_popup_successful_run_keeps_the_folder_registered(world, monkeypatch, capsys, keys, waits):
    folder = _new_folder(world)
    keys.type("\r", "MY_TOKEN\r", SECRET + "\r", "y\r")
    waits.answers = [False]

    code = _popup(monkeypatch, folder)

    assert code == 0
    assert _is_registered(folder)
    assert f"MY_TOKEN={SECRET}" in (folder / ".env").read_text(encoding="utf-8")


def test_popup_saved_with_warnings_keeps_the_folder_registered(world, monkeypatch, capsys, keys, waits):
    folder = _new_folder(world)
    _warn_on_connect(monkeypatch)
    keys.type("\r", "MY_TOKEN\r", SECRET + "\r", "y\r")

    code = _popup(monkeypatch, folder)

    assert code == 0
    assert _is_registered(folder)


def test_popup_connected_but_not_written_keeps_the_folder_registered(world, monkeypatch, capsys, keys, waits):
    folder = _new_folder(world)
    monkeypatch.setattr(
        pc, "_write_assignments",
        lambda project, file, values: pc._WriteOutcome("file_tracked_by_git", {}, False),
    )
    keys.type("\r", "MY_TOKEN\r", SECRET + "\r", "y\r")

    code = _popup(monkeypatch, folder)

    assert code == 1
    assert "Connected, not written: file_tracked_by_git" in capsys.readouterr().out
    assert "MY_TOKEN" in world.disk()
    assert _is_registered(folder)


def test_popup_timeout_in_a_registered_project_keeps_it_registered(world, monkeypatch, capsys, keys, waits):
    keys.type("MY_TOKEN\r")
    keys.idle()

    code = _popup(monkeypatch, world.folder)

    assert code == 1
    assert _is_registered(world.folder)


def test_popup_failed_undo_says_so_and_keeps_the_original_outcome(world, monkeypatch, capsys, keys, waits):
    folder = _new_folder(world)

    def refuse(path):
        raise pc.ConnectError("project_not_registered", {"project": path})

    monkeypatch.setattr(cli, "_forget_registration", refuse)
    keys.type("\r")
    keys.idle()

    code = _popup(monkeypatch, folder)

    captured = capsys.readouterr()
    assert code == 1
    assert "No input for 120 s. Nothing was saved. Closing." in captured.out
    assert "Could not undo registering " in captured.err
    assert captured.err.strip().endswith(": project_not_registered")
    assert str(folder.name) in captured.err
    assert waits.seen == []
