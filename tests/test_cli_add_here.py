"""`pushkey add --here`: a new key for a folder (project lookup, name list, file, value, connect).

Every test runs against a real V3 vault and a registered project folder
`tmp_path / "acme-web"` (tmp_path itself is the vault directory). Prompts are fed by
`feed(...)`: `builtins.input` and `getpass.getpass` are patched, and a prompt that runs
out of answers raises EOFError. Keys carry dummy values. Helpers turn an unexpected
exception into a failed assertion, so a RED run never reports an error before an assertion.
"""
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

import pushkey_agent_tokens as at
import pushkey_cli as cli
import pushkey_connect as pc
import pushkey_crypto
import pushkey_tiers
from pushkey_crypto import generate_recovery_code
from pushkey_vault import load_config, load_vault, save_config, save_vault

PASSWORD = "cli-add-here-password"
OLD = "old-secret-value"
SECRET = "s3cret-value-1"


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
        self.root = root
        self.folder = root / "acme-web"
        self.folder.mkdir()
        self.project, _ = pc.register_project(str(self.folder))
        save_vault(
            {"EXISTING": _entry(value=OLD)},
            PASSWORD, recovery_code=generate_recovery_code(),
        )
        self.vault, self.vault_key = load_vault(PASSWORD)

    def disk(self):
        loaded, _ = load_vault(PASSWORD)
        return loaded

    def refresh(self):
        self.vault, self.vault_key = load_vault(PASSWORD)

    def put(self, name, **extra):
        """Add a key straight to the vault file (a key that exists before the CLI runs)."""
        vault = self.disk()
        vault[name] = _entry(**extra)
        save_vault(vault, PASSWORD, vault_key=self.vault_key)
        self.refresh()

    def token(self, scopes):
        ok, value, _ = at.create_token("agent", list(scopes), self.vault_key)
        assert ok, value
        return value

    def folder_named(self, *parts):
        """A new, unregistered folder below the vault directory."""
        path = self.root.joinpath(*parts)
        path.mkdir(parents=True)
        return path

    def read(self, relpath=".env", folder=None):
        path = (folder or self.folder) / relpath
        return path.read_text(encoding="utf-8") if path.exists() else None


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("PUSHKEY_MASTER", PASSWORD)
    monkeypatch.delenv("PUSHKEY_AGENT_TOKEN", raising=False)
    # One SHA-256 instead of Argon2id: nothing here is about the KDF.
    monkeypatch.setattr(
        pushkey_crypto, "_derive_key_argon2",  # gitleaks:allow
        lambda password, salt: hashlib.sha256(salt + password.encode()).digest(),
    )
    monkeypatch.setattr(pushkey_tiers, "current_tier", lambda: "team")
    monkeypatch.setattr(cli, "_stdin_is_interactive", lambda: True)


@pytest.fixture
def world(tmp_path):
    return _World(tmp_path)


# -- helpers that keep a RED run on assertions ---------------------------------------


def _exit_code(call):
    """The SystemExit code of `call`, 0 when it returns, `repr(exc)` for any other exception."""
    try:
        call()
    except SystemExit as stop:
        return stop.code
    except Exception as exc:  # noqa: BLE001 - reported as a failed assertion by the caller
        return repr(exc)
    return 0


def _error_of(call):
    try:
        call()
    except Exception as exc:  # noqa: BLE001
        return exc
    return None


def _main(monkeypatch, *argv, token=None):
    full = ["pushkey"]
    if token:
        full += ["--token", token]
    monkeypatch.setattr(cli.sys, "argv", [*full, *argv])
    return _exit_code(cli.main)


def _here(monkeypatch, folder, *extra, token=None):
    return _main(monkeypatch, "add", "--here", "--folder", str(folder), *extra, token=token)


class _Feed:
    """The answers for the prompts of one run; what was asked is kept in `lines` and `secrets`."""

    def __init__(self, lines, secrets):
        self._lines = iter(lines)
        self._secrets = iter(secrets)
        self.lines = []
        self.secrets = []

    def ask_line(self, prompt=""):
        self.lines.append(prompt)
        try:
            return next(self._lines)
        except StopIteration:
            raise EOFError from None

    def ask_secret(self, prompt=""):
        self.secrets.append(prompt)
        try:
            return next(self._secrets)
        except StopIteration:
            raise EOFError from None


def feed(monkeypatch, lines=(), secrets=()):
    answers = _Feed(lines, secrets)
    monkeypatch.setattr("builtins.input", answers.ask_line)
    monkeypatch.setattr(cli.getpass, "getpass", answers.ask_secret)
    return answers


def _shell(monkeypatch, lines, vault, password, vault_key, scopes=None):
    feed_lines = iter(lines)
    monkeypatch.setattr(cli, "_setup_readline", lambda v, h: None)
    monkeypatch.setattr(cli, "_save_history", lambda rl, h: None)
    monkeypatch.setattr(cli, "_render_dashboard", lambda v: None)
    monkeypatch.setattr(cli, "_render_stale_warnings", lambda *a, **k: None)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(feed_lines))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": (_ for _ in ()).throw(EOFError()))
    return _error_of(lambda: cli._run_repl_session(vault, password, vault_key, scopes))


def _shell_cmd(world, cmd, rest, scopes, password=None):
    return _error_of(lambda: cli._handle_repl_command(cmd, rest, world.vault, password, world.vault_key, None, scopes=scopes))


def _write_template(folder, *names, template=".env.example"):
    (folder / template).write_text("".join(f"{name}=\n" for name in names), encoding="utf-8")


# -- a folder that is a registered project -----------------------------------------------


def test_here_registered_folder_lists_names_and_writes_file(world, monkeypatch, capsys):
    _write_template(world.folder, "OPENAI_API_KEY")
    asked = feed(monkeypatch, ["1", "y"], ["sk-abc+/=1"])

    code = _here(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert world.disk()["OPENAI_API_KEY"]["value"] == "sk-abc+/=1"
    assert [l for l in (world.read() or "").splitlines() if l.startswith("OPENAI_API_KEY")] == ["OPENAI_API_KEY=sk-abc+/=1"]
    assert "Project  acme-web" in out
    assert "Save to acme-web" in out
    assert "Not filled in yet (from .env.example):" in out
    assert "  1  OPENAI_API_KEY" in out
    assert asked.lines[0] == "Key name [1]: "
    assert asked.secrets == ["Value for OPENAI_API_KEY (hidden): "]


def test_here_typed_name_when_no_template(world, monkeypatch, capsys):
    asked = feed(monkeypatch, ["MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")
    assert "MY_TOKEN" in world.disk()
    assert asked.lines[0] == "Key name: "
    assert "Folder   " + str(world.project) in capsys.readouterr().out


def test_here_typed_name_already_in_file_still_previews(world, monkeypatch, capsys):
    (world.folder / ".env").write_text("MY_TOKEN=old\n", encoding="utf-8")
    feed(monkeypatch, ["MY_TOKEN", "n"], [SECRET])

    _here(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert "Save to" in out
    assert "Cancelled." in out
    assert (world.read() or "").strip() == "MY_TOKEN=old"


def test_here_lowercase_template_name_keeps_var_case(world, monkeypatch):
    _write_template(world.folder, "openai_key")
    feed(monkeypatch, ["1", "y"], [SECRET])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert "OPENAI_KEY" in world.disk()
    assert f"openai_key={SECRET}" in (world.read() or "").splitlines()


def test_here_name_given_on_the_command_line_is_not_asked(world, monkeypatch):
    asked = feed(monkeypatch, ["y"], [SECRET])

    code = _here(monkeypatch, world.folder, "MY_TOKEN")

    assert code == 0
    assert asked.lines == ["Confirm? [y/N] "]
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")


def test_here_main_returns_none_so_the_exit_status_is_zero(world, monkeypatch):
    feed(monkeypatch, ["MY_TOKEN", "y"], [SECRET])
    monkeypatch.setattr(cli.sys, "argv", ["pushkey", "add", "--here", "--folder", str(world.folder)])
    outcome = []

    def run():
        outcome.append(cli.main())

    assert _exit_code(run) == 0
    assert outcome == [None]


def test_here_folder_with_spaces_and_unicode(world, monkeypatch):
    folder = world.folder_named("My Projects", "caf\u00e9 app")
    pc.register_project(str(folder))
    feed(monkeypatch, ["MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, folder)

    assert code == 0
    assert f"MY_TOKEN={SECRET}" in (world.read(folder=folder) or "")


def test_here_never_prints_the_value(world, monkeypatch, capsys):
    feed(monkeypatch, ["MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, world.folder)

    captured = capsys.readouterr()
    assert code == 0
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")
    assert SECRET not in captured.out + captured.err


def test_here_empty_value_is_a_usage_error(world, monkeypatch, capsys):
    before = world.disk()
    feed(monkeypatch, ["MY_TOKEN"], [""])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_USAGE
    assert "the value cannot be empty" in capsys.readouterr().err
    assert world.disk() == before


# -- a folder that is not registered yet ---------------------------------------------------


def test_here_unregistered_folder_registers_on_enter(world, monkeypatch, capsys):
    folder = world.folder_named("newproj")
    asked = feed(monkeypatch, ["", "X", "y"], [SECRET])

    code = _here(monkeypatch, folder)

    out = capsys.readouterr().out
    assert code == 0
    assert "This folder isn't a Pushkey project yet." in out
    assert asked.lines[0] == 'Register it as "newproj"? [Y/n] '
    found = pc.nearest_registered(load_config(), str(folder))
    assert found is not None and found[1] == ""
    assert f"X={SECRET}" in (world.read(folder=folder) or "")


def test_here_unregistered_folder_no_cancels(world, monkeypatch, capsys):
    folder = world.folder_named("newproj")
    before = world.disk()
    feed(monkeypatch, ["n"], [SECRET])

    code = _here(monkeypatch, folder)

    assert code == cli.EXIT_ERROR
    assert "Cancelled." in capsys.readouterr().out
    assert pc.nearest_registered(load_config(), str(folder)) is None
    assert world.disk() == before


# -- a folder inside a registered project --------------------------------------------------


def _web_folder(world):
    web = world.folder / "web"
    web.mkdir()
    (web / "vite.config.ts").write_text("export default {}\n", encoding="utf-8")
    return web


def test_here_subfolder_choice_1_writes_subfolder_file(world, monkeypatch, capsys):
    web = _web_folder(world)
    asked = feed(monkeypatch, ["1", "WEB_KEY", "y"], [SECRET])

    code = _here(monkeypatch, web)

    out = capsys.readouterr().out
    assert code == 0
    assert "This is inside project acme-web." in out
    assert "  1  Save to acme-web (web/.env.local)" in out
    assert "  2  Make web its own project" in out
    assert asked.lines[0].endswith("[1]: ")
    assert f"WEB_KEY={SECRET}" in (world.read("web/.env.local") or "")
    assert pc.nearest_registered(load_config(), str(web)) == (world.project, "web")


def test_here_subfolder_enter_means_choice_1(world, monkeypatch):
    web = _web_folder(world)
    feed(monkeypatch, ["", "WEB_KEY", "y"], [SECRET])

    code = _here(monkeypatch, web)

    assert code == 0
    assert f"WEB_KEY={SECRET}" in (world.read("web/.env.local") or "")


def test_here_subfolder_choice_2_registers_subfolder(world, monkeypatch):
    web = _web_folder(world)
    feed(monkeypatch, ["2", "WEB_KEY", "y"], [SECRET])

    code = _here(monkeypatch, web)

    found = pc.nearest_registered(load_config(), str(web))
    assert code == 0
    assert found is not None and found[1] == ""
    assert found[0] != world.project
    assert f"WEB_KEY={SECRET}" in (world.read(".env.local", folder=web) or "")


def test_here_subfolder_choice_2_free_tier_project_limit(world, monkeypatch, capsys):
    web = _web_folder(world)
    monkeypatch.setattr(pushkey_tiers, "current_tier", lambda: "free")
    monkeypatch.delenv("PUSHKEY_MASTER")
    before = world.disk()
    projects_before = pc.registered_projects(load_config())
    asked = feed(monkeypatch, ["2", "WEB_KEY", "y"], [SECRET])

    code = _here(monkeypatch, web)

    err = capsys.readouterr().err
    assert code == cli.EXIT_USAGE
    assert asked.secrets == []  # refused before the master password is asked
    assert 'Your free plan allows 1 project, and "acme-web" is registered already.' in err
    assert f'pushkey project remove "{world.project}"' in err
    assert world.disk() == before
    assert pc.registered_projects(load_config()) == projects_before
    assert world.read(".env.local", folder=web) is None


def test_here_free_plan_full_refuses_a_new_folder_before_the_password(world, monkeypatch, capsys):
    folder = world.folder_named("newproj")
    monkeypatch.setattr(pushkey_tiers, "current_tier", lambda: "free")
    monkeypatch.delenv("PUSHKEY_MASTER")
    before = world.disk()
    asked = feed(monkeypatch, [], [])

    code = _here(monkeypatch, folder)

    captured = capsys.readouterr()
    assert code == cli.EXIT_USAGE
    assert asked.lines == [] and asked.secrets == []  # no register question, no password
    assert "This folder isn't a Pushkey project yet." in captured.out
    assert 'Your free plan allows 1 project, and "acme-web" is registered already.' in captured.err
    assert f'pushkey project remove "{world.project}"' in captured.err
    assert "upgrade" in captured.err
    assert pc.nearest_registered(load_config(), str(folder)) is None
    assert world.disk() == before


def test_here_plan_with_room_still_asks_to_register(world, monkeypatch):
    folder = world.folder_named("newproj")
    monkeypatch.setattr(pushkey_tiers, "current_tier", lambda: "starter")  # 3 projects, 1 used
    asked = feed(monkeypatch, ["", "MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, folder)

    assert code == 0
    assert asked.lines[0] == 'Register it as "newproj"? [Y/n] '
    assert pc.nearest_registered(load_config(), str(folder)) is not None


# -- a store that is not migrated yet ---------------------------------------------------------


def test_here_migration_pending_resolves_after_unlock(world, monkeypatch, capsys):
    save_config({"projects": {"acme": {
        "path": str(world.folder), "keys": [], "added": "2026-01-02", "target_env": "dev",
    }}})
    asked = feed(monkeypatch, ["MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert asked.lines[0] == "Key name: "
    assert "Project  acme" in out
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")


# -- command line rules ------------------------------------------------------------------------


def test_add_without_name_and_without_here_is_a_usage_error(world, monkeypatch, capsys):
    assert _main(monkeypatch, "add") == 2
    assert "the following arguments are required: name" in capsys.readouterr().err


def test_here_with_project_is_a_usage_error(world, monkeypatch, capsys):
    assert _main(monkeypatch, "add", "--here", "--project", str(world.folder)) == 2
    assert "--here cannot be combined with --project" in capsys.readouterr().err


@pytest.mark.parametrize("option", [["--folder", "X"], ["--popup"], ["--idle-timeout", "5"]])
def test_here_only_options_without_here_are_usage_errors(world, monkeypatch, capsys, option):
    assert _main(monkeypatch, "add", "MY_TOKEN", *option) == 2
    assert f"{option[0]} needs --here" in capsys.readouterr().err


def test_here_never_takes_a_value_on_the_command_line(world, monkeypatch, capsys):
    before = world.disk()

    code = _here(monkeypatch, world.folder, "MY_TOKEN", SECRET)

    err = capsys.readouterr().err
    assert code == 2
    assert "--here never takes a value on the command line" in err
    assert SECRET not in err
    assert world.disk() == before


def test_add_without_here_still_needs_a_name_in_the_shell(world, monkeypatch, capsys):
    result = _shell_cmd(world, "add", ["--notes", "x"], None, password=PASSWORD)

    assert result is None, repr(result)
    assert "the following arguments are required: name" in capsys.readouterr().err


def test_clean_folder_arg_drive_root():
    assert cli._clean_folder_arg('D:"') == "D:\\"


def test_clean_folder_arg_plain():
    assert cli._clean_folder_arg(r"C:\a b\c") == r"C:\a b\c"


def test_clean_folder_arg_strips_one_trailing_quote():
    assert cli._clean_folder_arg('C:\\a b\\c"') == r"C:\a b\c"


# -- agent tokens ------------------------------------------------------------------------------


def test_token_without_inject_cannot_use_here(world, monkeypatch, capsys):
    token = world.token(["write"])
    before = world.disk()
    feed(monkeypatch, [], [])

    code = _here(monkeypatch, world.folder, token=token)

    assert code == cli.EXIT_AUTH
    assert "'inject'" in capsys.readouterr().err
    assert world.disk() == before


def test_token_cannot_register_via_here(world, monkeypatch, capsys):
    folder = world.folder_named("newproj")
    token = world.token(["write", "inject"])
    before = world.disk()
    config_before = load_config()
    asked = feed(monkeypatch, ["y", "MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, folder, token=token)

    assert code == cli.EXIT_AUTH
    assert 'Registering a folder needs the master password. Run: pushkey project add "' in capsys.readouterr().err
    assert asked.lines == [] and asked.secrets == []
    assert load_config() == config_before
    assert world.disk() == before
    assert world.read(folder=folder) is None


def test_token_cannot_register_subfolder_via_choice_2(world, monkeypatch, capsys):
    web = _web_folder(world)
    token = world.token(["write", "inject"])
    before = world.disk()
    config_before = load_config()
    asked = feed(monkeypatch, ["2", "WEB_KEY", "y"], [SECRET])

    code = _here(monkeypatch, web, token=token)

    assert code == cli.EXIT_AUTH
    assert "Registering a folder needs the master password." in capsys.readouterr().err
    assert len(asked.lines) == 1 and asked.secrets == []
    assert pc.nearest_registered(load_config(), str(web)) == (world.project, "web")
    assert load_config() == config_before
    assert world.disk() == before


def test_token_typed_at_the_password_prompt_cannot_register(world, monkeypatch, capsys):
    folder = world.folder_named("newproj")
    token = world.token(["write", "inject"])
    monkeypatch.delenv("PUSHKEY_MASTER")
    before = world.disk()
    config_before = load_config()
    asked = feed(monkeypatch, ["", "MY_TOKEN", "y"], [token, SECRET])

    code = _here(monkeypatch, folder)

    assert code == cli.EXIT_AUTH
    assert "Registering a folder needs the master password." in capsys.readouterr().err
    assert asked.secrets == ["Master password: "]
    assert load_config() == config_before
    assert world.disk() == before


def test_token_can_save_to_registered_project(world, monkeypatch):
    token = world.token(["write", "inject"])
    feed(monkeypatch, ["MY_TOKEN", "y"], ["v1"])

    code = _here(monkeypatch, world.folder, token=token)

    assert code == 0
    assert "MY_TOKEN=v1" in (world.read() or "")


# -- the shell ---------------------------------------------------------------------------------


def test_shell_refuses_add_here(world, monkeypatch, capsys):
    before = world.disk()

    error = _shell(
        monkeypatch, [f'add --here --folder "{world.folder}"', "exit"],
        world.vault, PASSWORD, world.vault_key,
    )

    captured = capsys.readouterr()
    assert error is None, repr(error)
    assert "add --here runs from a folder window, not inside the shell." in captured.out + captured.err
    assert world.read() is None
    assert world.disk() == before


# -- fix round 1: --as and --file with --here, name checked before the value, the result --------


def _spy_add_here(monkeypatch):
    """What `_add_here` returns (the value the popup pause reads); the real function still runs."""
    seen = []
    real = cli._add_here

    def spy(*args, **kwargs):
        outcome = real(*args, **kwargs)
        seen.append(outcome)
        return outcome

    monkeypatch.setattr(cli, "_add_here", spy)
    return seen


def test_here_as_option_names_the_variable_in_the_file(world, monkeypatch):
    feed(monkeypatch, ["y"], [SECRET])

    code = _here(monkeypatch, world.folder, "MY_TOKEN", "--as", "OTHER_VAR")

    lines = (world.read() or "").splitlines()
    assert code == 0
    assert "MY_TOKEN" in world.disk()
    assert f"OTHER_VAR={SECRET}" in lines
    assert not any(line.startswith("MY_TOKEN=") for line in lines)


def test_here_file_option_writes_that_file(world, monkeypatch):
    feed(monkeypatch, ["MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, world.folder, "--file", ".env.dev")

    assert code == 0
    assert f"MY_TOKEN={SECRET}" in (world.read(".env.dev") or "")
    assert world.read(".env") is None


def test_here_file_option_names_come_from_the_templates_beside_that_file(world, monkeypatch, capsys):
    web = _web_folder(world)
    _write_template(world.folder, "ROOT_ONLY")
    _write_template(web, "WEB_ONLY")
    feed(monkeypatch, ["1", "y"], [SECRET])

    code = _here(monkeypatch, world.folder, "--file", "web/.env.dev")

    out = capsys.readouterr().out
    assert code == 0
    assert "  1  WEB_ONLY" in out
    assert "ROOT_ONLY" not in out
    assert f"WEB_ONLY={SECRET}" in (world.read("web/.env.dev") or "")


def test_here_subfolder_choice_line_shows_the_file_option(world, monkeypatch, capsys):
    web = _web_folder(world)
    feed(monkeypatch, ["1", "WEB_KEY", "y"], [SECRET])

    code = _here(monkeypatch, web, "--file", "web/.env.dev")

    out = capsys.readouterr().out
    assert code == 0
    assert "  1  Save to acme-web (web/.env.dev)" in out
    assert "web/.env.local" not in out
    assert f"WEB_KEY={SECRET}" in (world.read("web/.env.dev") or "")


@pytest.mark.parametrize("spelling", ["./web/.env", r"web\.env"])
def test_here_unnormalised_file_option_label_and_names_share_one_folder(world, monkeypatch, capsys, spelling):
    web = _web_folder(world)
    _write_template(world.folder, "ROOT_ONLY", template=".env.sample")
    _write_template(web, "WEB_ONLY")
    feed(monkeypatch, ["1", "y"], [SECRET])

    code = _here(monkeypatch, world.folder, "--file", spelling)

    out = capsys.readouterr().out
    assert code == 0
    assert "Not filled in yet (from .env.example):" in out
    assert "  1  WEB_ONLY" in out
    assert "ROOT_ONLY" not in out
    assert ".env.sample" not in out


@pytest.mark.parametrize("via", ["typed", "argument"])
def test_here_invalid_name_is_refused_before_the_value_is_asked(world, monkeypatch, capsys, via):
    before = world.disk()
    asked = feed(monkeypatch, ["MY TOKEN"] if via == "typed" else [], [SECRET])
    extra = [] if via == "typed" else ["MY TOKEN"]

    code = _here(monkeypatch, world.folder, *extra)

    expected, expected_code = cli._describe_core_error(pc.ConnectError("invalid_var", {"var": "MY TOKEN"}))
    assert asked.secrets == []
    assert code == expected_code == cli.EXIT_USAGE
    assert expected in capsys.readouterr().err
    assert world.disk() == before
    assert world.read() is None


def test_add_here_returns_true_after_the_file_is_written(world, monkeypatch):
    seen = _spy_add_here(monkeypatch)
    feed(monkeypatch, ["MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert f"MY_TOKEN={SECRET}" in (world.read() or "")
    assert seen == [True]


def test_add_here_returns_false_when_the_user_answers_no_at_confirm(world, monkeypatch):
    seen = _spy_add_here(monkeypatch)
    before = world.disk()
    feed(monkeypatch, ["MY_TOKEN", "n"], [SECRET])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert seen == [False]
    assert world.read() is None
    assert world.disk() == before


def test_add_here_returns_false_when_the_file_is_tracked_by_git(world, monkeypatch, capsys):
    seen = _spy_add_here(monkeypatch)
    monkeypatch.setattr(
        pc, "_write_assignments",
        lambda project, file, values: pc._WriteOutcome("file_tracked_by_git", {}, False),
    )
    feed(monkeypatch, ["MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert "Connected, not written: file_tracked_by_git" in capsys.readouterr().out
    assert seen == [False]


# -- a key name that is already in the vault ---------------------------------------------------

NEW = "new-val"
NAME = "OPENAI_API_KEY"


def _other_project(world, name=NAME, **extra):
    """A second registered folder whose .env holds `name` (OLD), with the vault key connected to it."""
    other = world.folder_named("other-web")
    path, _ = pc.register_project(str(other))
    (other / ".env").write_text(f"{name}={OLD}\n", encoding="utf-8")
    connections = [{"project": path, "file": ".env", "var": name, "added": "2026-01-01T00:00:00"}]
    world.put(name, value=OLD, connections=connections, projects=[path], **extra)
    return other


def _connect_here_too(world, name=NAME):
    """The key is also connected to this project's .env (which holds OLD already)."""
    (world.folder / ".env").write_text(f"{name}={OLD}\n", encoding="utf-8")
    vault = world.disk()
    vault[name]["connections"].append(
        {"project": world.project, "file": ".env", "var": name, "added": "2026-01-01T00:00:00"}
    )
    vault[name]["projects"].append(world.project)
    save_vault(vault, PASSWORD, vault_key=world.vault_key)
    world.refresh()


def _lines_of(text):
    return (text or "").splitlines()


def test_here_existing_key_name_shows_the_four_choices(world, monkeypatch, capsys):
    other = _other_project(world)
    before = world.disk()
    asked = feed(monkeypatch, [NAME], [])

    code = _here(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert f"{NAME} is already in the vault." in out
    assert "Used in  other-web  .env" in out
    assert "  1  Connect the saved key here (no typing)" in out
    assert "  2  Replace its value everywhere it's used, and connect it here" in out
    assert "  3  Save a separate key for this project (asks for a vault name)" in out
    assert "  4  Cancel" in out
    assert asked.lines == ["Key name: ", "Choice [1]: "]
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read(folder=other) == f"{NAME}={OLD}\n"


def test_existing_key_choice_1_connects_without_asking_value(world, monkeypatch):
    other = _other_project(world)
    asked = feed(monkeypatch, [NAME, "1", "y"], [])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert asked.secrets == []
    assert asked.lines == ["Key name: ", "Choice [1]: ", "Confirm? [y/N] "]
    assert f"{NAME}={OLD}" in _lines_of(world.read())
    assert world.disk()[NAME]["value"] == OLD
    assert world.read(folder=other) == f"{NAME}={OLD}\n"
    assert len(world.disk()[NAME]["connections"]) == 2


def test_existing_key_empty_choice_means_connect(world, monkeypatch):
    _other_project(world)
    asked = feed(monkeypatch, [NAME, "", "y"], [])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert asked.secrets == []
    assert f"{NAME}={OLD}" in _lines_of(world.read())


def test_existing_key_unknown_choice_asks_again(world, monkeypatch, capsys):
    _other_project(world)
    asked = feed(monkeypatch, [NAME, "9", "4"], [])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert "Enter 1, 2, 3 or 4." in capsys.readouterr().out
    assert asked.lines == ["Key name: ", "Choice [1]: ", "Choice [1]: "]
    assert world.read() is None


def test_existing_key_end_of_input_at_the_choice_cancels(world, monkeypatch, capsys):
    _other_project(world)
    before = world.disk()
    feed(monkeypatch, [NAME], [])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert "Cancelled." in capsys.readouterr().out
    assert world.disk() == before
    assert world.read() is None


def test_choice_2_declined_changes_nothing(world, monkeypatch, capsys):
    other = _other_project(world)
    before = world.disk()
    asked = feed(monkeypatch, [NAME, "2", "n"], [NEW])

    code = _here(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert asked.secrets == [f"New value for {NAME} (hidden): "]
    assert asked.lines[-1] == "Replace and update these files? [y/N] "
    assert "Cancelled." in out
    assert world.disk() == before
    assert world.disk()[NAME]["value"] == OLD
    assert world.read(folder=other) == f"{NAME}={OLD}\n"
    assert world.read() is None


def test_choice_2_confirmed_rotates_updates_other_and_connects(world, monkeypatch, capsys):
    other = _other_project(world)
    asked = feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    captured = capsys.readouterr()
    assert code == 0
    assert asked.lines == ["Key name: ", "Choice [1]: ", "Replace and update these files? [y/N] "]
    disk = world.disk()[NAME]
    assert disk["value"] == NEW
    assert disk["history"][0]["value"] == OLD
    assert f"{NAME}={NEW}" in _lines_of(world.read(folder=other))
    assert f"{NAME}={NEW}" in _lines_of(world.read())
    assert len(disk["connections"]) == 2
    assert NEW not in captured.out + captured.err
    assert OLD not in captured.out + captured.err


def test_choice_2_lists_files_before_asking(world, monkeypatch, capsys):
    _other_project(world)
    asked = feed(monkeypatch, [NAME, "2", "n"], [NEW])
    snapshots = []
    ask_line = asked.ask_line

    def spy(prompt=""):
        if prompt.startswith("Replace and update"):
            snapshots.append(capsys.readouterr().out)
        return ask_line(prompt)

    monkeypatch.setattr("builtins.input", spy)

    _here(monkeypatch, world.folder)

    assert len(snapshots) == 1
    before_question = snapshots[0]
    assert "Will update:" in before_question
    assert "  other-web  .env" in before_question.partition("Will update:")[2]
    assert "Save to acme-web" in before_question


def test_choice_2_empty_value_changes_nothing(world, monkeypatch, capsys):
    other = _other_project(world)
    before = world.disk()
    feed(monkeypatch, [NAME, "2"], [""])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_USAGE
    assert "the value cannot be empty" in capsys.readouterr().err
    assert world.disk() == before
    assert world.read(folder=other) == f"{NAME}={OLD}\n"


def test_choice_2_already_connected_here_updates_both_without_a_preview(world, monkeypatch, capsys):
    other = _other_project(world)
    _connect_here_too(world)
    asked = feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    out = capsys.readouterr().out
    assert code == 0
    assert "Save to" not in out
    assert asked.lines == ["Key name: ", "Choice [1]: ", "Replace and update these files? [y/N] "]
    assert world.disk()[NAME]["value"] == NEW
    assert f"{NAME}={NEW}" in _lines_of(world.read())
    assert f"{NAME}={NEW}" in _lines_of(world.read(folder=other))
    assert len(world.disk()[NAME]["connections"]) == 2


def test_choice_2_extra_confirmation_declined_changes_nothing(world, monkeypatch):
    other = _other_project(world, env="prod")
    before = world.disk()
    asked = feed(monkeypatch, [NAME, "2", "y", "n"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert asked.lines[-1] == "This key is for another environment. Continue? [y/N] "
    assert world.disk() == before
    assert world.read(folder=other) == f"{NAME}={OLD}\n"
    assert world.read() is None


def test_choice_2_extra_confirmation_accepted_rotates_and_connects(world, monkeypatch):
    other = _other_project(world, env="prod")
    asked = feed(monkeypatch, [NAME, "2", "y", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert asked.lines[-1] == "This key is for another environment. Continue? [y/N] "
    assert world.disk()[NAME]["value"] == NEW
    assert f"{NAME}={NEW}" in _lines_of(world.read(folder=other))
    assert f"{NAME}={NEW}" in _lines_of(world.read())


def test_choice_3_separate_vault_name(world, monkeypatch):
    other = _other_project(world)
    asked = feed(monkeypatch, [NAME, "3", "", "y"], ["sk-sep"])

    code = _here(monkeypatch, world.folder)

    disk = world.disk()
    assert code == 0
    assert asked.lines[2:3] == [f"Vault name [{NAME}_ACME_WEB]: "]
    assert asked.secrets == [f"Value for {NAME}_ACME_WEB (hidden): "]
    assert disk.get(f"{NAME}_ACME_WEB", {}).get("value") == "sk-sep"
    assert f"{NAME}=sk-sep" in _lines_of(world.read())
    assert disk[NAME]["value"] == OLD
    assert world.read(folder=other) == f"{NAME}={OLD}\n"


def test_choice_3_typed_vault_name(world, monkeypatch):
    _other_project(world)
    feed(monkeypatch, [NAME, "3", "my_second_key", "y"], ["sk-sep"])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert world.disk().get("MY_SECOND_KEY", {}).get("value") == "sk-sep"
    assert f"{NAME}=sk-sep" in _lines_of(world.read())


@pytest.mark.parametrize("typed", [NAME, NAME.lower(), "EXISTING"])
def test_choice_3_rejects_existing_vault_name(world, monkeypatch, capsys, typed):
    _other_project(world)
    before = world.disk()
    asked = feed(monkeypatch, [NAME, "3", typed], ["sk-sep"])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_USAGE
    assert "key_exists" in capsys.readouterr().err
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read() is None


def test_choice_3_rejects_a_vault_name_that_is_not_a_variable_name(world, monkeypatch, capsys):
    _other_project(world)
    before = world.disk()
    asked = feed(monkeypatch, [NAME, "3", "two words"], ["sk-sep"])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_USAGE
    assert "invalid_var" in capsys.readouterr().err
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read() is None


def test_choice_4_cancels(world, monkeypatch, capsys):
    other = _other_project(world)
    before = world.disk()
    asked = feed(monkeypatch, [NAME, "4"], ["never-asked"])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert "Cancelled." in capsys.readouterr().out
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read(folder=other) == f"{NAME}={OLD}\n"
    assert world.read() is None


def test_existing_key_invalid_variable_name_is_refused_before_any_value(world, monkeypatch, capsys):
    other = _other_project(world)
    before = world.disk()
    asked = feed(monkeypatch, ["2"], [NEW])

    code = _here(monkeypatch, world.folder, NAME, "--as", "bad name")

    assert code == cli.EXIT_USAGE
    assert "invalid_var" in capsys.readouterr().err
    assert asked.secrets == []
    assert asked.lines == []
    assert world.disk() == before
    assert world.read(folder=other) == f"{NAME}={OLD}\n"


def test_existing_key_as_option_names_the_variable_in_the_file(world, monkeypatch):
    _other_project(world)
    feed(monkeypatch, ["1", "y"], [])

    code = _here(monkeypatch, world.folder, NAME, "--as", "OTHER_VAR")

    assert code == 0
    assert f"OTHER_VAR={OLD}" in _lines_of(world.read())


@pytest.mark.parametrize(
    "lines, secrets, expected",
    [
        (["1", "y"], [], True),
        (["2", "y"], [NEW], True),
        (["2", "n"], [NEW], False),
        (["3", "", "y"], ["sk-sep"], True),
        (["4"], [], False),
    ],
    ids=["connect", "replace", "replace-declined", "separate", "cancel"],
)
def test_add_here_returns_true_only_when_the_file_here_holds_the_value(
    world, monkeypatch, lines, secrets, expected
):
    _other_project(world)
    seen = _spy_add_here(monkeypatch)
    feed(monkeypatch, [NAME, *lines], secrets)

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert seen == [expected]


def test_add_here_returns_true_for_replace_when_already_connected_here(world, monkeypatch):
    _other_project(world)
    _connect_here_too(world)
    seen = _spy_add_here(monkeypatch)
    feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert seen == [True]


def test_add_here_returns_false_when_replace_cannot_write_the_file_here(world, monkeypatch, capsys):
    _other_project(world)
    seen = _spy_add_here(monkeypatch)
    monkeypatch.setattr(
        pc, "_write_assignments",
        lambda project, file, values: pc._WriteOutcome("file_tracked_by_git", {}, False),
    )
    feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert world.disk()[NAME]["value"] == NEW
    assert seen == [False]
    assert NEW not in capsys.readouterr().out


# -- fix round 1: every check that needs no value runs before the hidden prompt ----------------


def _track_env(world, text="A=1\n"):
    """This project's .env exists and git tracks it (a connect or sync must refuse it)."""
    import subprocess
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    (world.folder / ".env").write_text(text, encoding="utf-8")
    subprocess.run([*git, "init"], cwd=world.folder, check=True, capture_output=True)
    subprocess.run([*git, "add", "-f", ".env"], cwd=world.folder, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-m", "x"], cwd=world.folder, check=True, capture_output=True)


def test_choice_3_refuses_a_variable_the_original_key_holds_before_asking_the_value(world, monkeypatch, capsys):
    other = _other_project(world)
    _connect_here_too(world)
    before = world.disk()
    here_before = world.read()
    asked = feed(monkeypatch, [NAME, "3", ""], ["sk-sep"])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_USAGE
    assert "var_taken" in capsys.readouterr().err
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read() == here_before
    assert world.read(folder=other) == f"{NAME}={OLD}\n"


def test_choice_3_refuses_a_file_git_tracks_before_asking_the_value(world, monkeypatch, capsys):
    _other_project(world)
    _track_env(world)
    before = world.disk()
    asked = feed(monkeypatch, [NAME, "3", ""], ["sk-sep"])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_IO
    assert "file_tracked_by_git" in capsys.readouterr().err
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read() == "A=1\n"


def test_choice_2_refuses_a_variable_another_key_holds_before_asking_the_value(world, monkeypatch, capsys):
    other = _other_project(world)
    world.put(
        "HOLDER", value="holder-val",
        connections=[{"project": world.project, "file": ".env", "var": NAME, "added": "2026-01-01T00:00:00"}],
        projects=[world.project],
    )
    before = world.disk()
    asked = feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_USAGE
    assert "var_taken" in capsys.readouterr().err
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read(folder=other) == f"{NAME}={OLD}\n"
    assert world.read() is None


def test_choice_2_refuses_a_file_git_tracks_before_asking_the_value(world, monkeypatch, capsys):
    other = _other_project(world)
    _track_env(world)
    before = world.disk()
    asked = feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_IO
    assert "file_tracked_by_git" in capsys.readouterr().err
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read(folder=other) == f"{NAME}={OLD}\n"
    assert world.read() == "A=1\n"


def test_add_here_returns_false_when_replace_cannot_write_the_file_connected_here(world, monkeypatch, capsys):
    other = _other_project(world)
    _connect_here_too(world)
    _track_env(world, f"{NAME}={OLD}\n")
    seen = _spy_add_here(monkeypatch)
    feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert world.disk()[NAME]["value"] == NEW
    assert f"{NAME}={NEW}" in _lines_of(world.read(folder=other))
    assert world.read() == f"{NAME}={OLD}\n"
    assert seen == [False]
    assert NEW not in capsys.readouterr().out


# -- final fix B (R20): the result tells the popup a save left something undone ----------------


def _warn_on_connect(monkeypatch):
    """Every real connect still writes, but its result carries a warning."""
    real = pc.connect

    def connect(**kwargs):
        result = real(**kwargs)
        result.warning = "last_error_not_recorded"
        return result

    monkeypatch.setattr(pc, "connect", connect)


def _track_in(folder, text):
    import subprocess
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    (folder / ".env").write_text(text, encoding="utf-8")
    subprocess.run([*git, "init"], cwd=folder, check=True, capture_output=True)
    subprocess.run([*git, "add", "-f", ".env"], cwd=folder, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-m", "x"], cwd=folder, check=True, capture_output=True)


def _boom_sync(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(pc, "sync", boom)


@pytest.mark.parametrize(
    "lines, secrets",
    [
        (["MY_TOKEN", "y"], [SECRET]),
        ([NAME, "1", "y"], []),
        ([NAME, "2", "y"], [NEW]),
        ([NAME, "3", "", "y"], ["sk-sep"]),
    ],
    ids=["new-key", "connect", "replace", "separate"],
)
def test_add_here_returns_saved_with_warnings_when_the_connect_here_carried_a_warning(
    world, monkeypatch, lines, secrets
):
    _other_project(world)
    seen = _spy_add_here(monkeypatch)
    _warn_on_connect(monkeypatch)
    feed(monkeypatch, lines, secrets)

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert len(seen) == 1 and seen[0] is cli._SAVED_WITH_WARNINGS
    assert world.read() is not None


def test_add_here_returns_saved_with_warnings_when_the_sync_raised(world, monkeypatch):
    _other_project(world)
    seen = _spy_add_here(monkeypatch)
    _boom_sync(monkeypatch)
    feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert len(seen) == 1 and seen[0] is cli._SAVED_WITH_WARNINGS
    assert f"{NAME}={NEW}" in _lines_of(world.read())


def test_add_here_returns_saved_with_warnings_when_another_file_was_not_updated(world, monkeypatch, capsys):
    other = _other_project(world)
    _track_in(other, f"{NAME}={OLD}\n")
    seen = _spy_add_here(monkeypatch)
    feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert len(seen) == 1 and seen[0] is cli._SAVED_WITH_WARNINGS
    assert "Not updated: other-web .env (file_tracked_by_git)" in capsys.readouterr().out
    assert f"{NAME}={NEW}" in _lines_of(world.read())


def test_add_here_returns_saved_with_warnings_when_connected_here_and_another_file_was_not_updated(
    world, monkeypatch
):
    other = _other_project(world)
    _connect_here_too(world)
    _track_in(other, f"{NAME}={OLD}\n")
    seen = _spy_add_here(monkeypatch)
    feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert len(seen) == 1 and seen[0] is cli._SAVED_WITH_WARNINGS
    assert f"{NAME}={NEW}" in _lines_of(world.read())


def test_add_here_replace_connected_here_with_a_raising_sync_returns_false(world, monkeypatch, capsys):
    _other_project(world)
    _connect_here_too(world)
    seen = _spy_add_here(monkeypatch)
    _boom_sync(monkeypatch)
    feed(monkeypatch, [NAME, "2", "y"], [NEW])

    code = _here(monkeypatch, world.folder)

    assert code == 0
    assert seen == [False]
    assert "was rotated but its connected files were not updated" in capsys.readouterr().err
    assert world.disk()[NAME]["value"] == NEW


def test_after_value_change_returns_none_when_the_sync_raised(world, monkeypatch, capsys):
    _other_project(world)
    _boom_sync(monkeypatch)

    outcome = cli._after_value_change(NAME, world.vault, PASSWORD, world.vault_key, None)

    assert outcome is None
    assert "Retry with: pushkey sync" in capsys.readouterr().err


# -- final fix B (R21): a folder registered in this run is unregistered when nothing is saved --


def test_here_error_exit_after_registering_leaves_the_folder_unregistered(world, monkeypatch, capsys):
    folder = world.folder_named("newproj")
    before = world.disk()
    feed(monkeypatch, ["", "MY_TOKEN"], [""])

    code = _here(monkeypatch, folder)

    assert code == cli.EXIT_USAGE
    assert "the value cannot be empty" in capsys.readouterr().err
    assert pc.nearest_registered(load_config(), str(folder)) is None
    assert world.disk() == before


def test_here_declined_confirm_after_registering_leaves_the_folder_unregistered(world, monkeypatch):
    folder = world.folder_named("newproj")
    feed(monkeypatch, ["", "MY_TOKEN", "n"], [SECRET])

    code = _here(monkeypatch, folder)

    assert code == 0
    assert pc.nearest_registered(load_config(), str(folder)) is None
    assert "MY_TOKEN" not in world.disk()


def test_here_unregistered_folder_that_saved_stays_registered(world, monkeypatch):
    folder = world.folder_named("newproj")
    feed(monkeypatch, ["", "MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, folder)

    assert code == 0
    assert pc.nearest_registered(load_config(), str(folder)) is not None


def test_here_pre_registered_project_stays_registered_after_an_error_exit(world, monkeypatch):
    feed(monkeypatch, ["MY_TOKEN"], [""])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_USAGE
    assert pc.nearest_registered(load_config(), str(world.folder)) is not None


def test_here_undo_keeps_an_allowlist_link_made_before_this_run(world, monkeypatch, capsys):
    folder = world.folder_named("newproj")
    world.put("LISTED", projects=[str(folder)])
    feed(monkeypatch, ["", "MY_TOKEN"], [""])

    code = _here(monkeypatch, folder)

    assert code == cli.EXIT_USAGE
    assert pc.nearest_registered(load_config(), str(folder)) is None
    assert world.disk()["LISTED"]["projects"] == [str(folder)]


def test_add_without_name_reports_through_the_add_command(world, monkeypatch, capsys):
    assert _main(monkeypatch, "add") == 2
    err = capsys.readouterr().err
    assert "pushkey add: error: the following arguments are required: name" in err
    assert "usage: pushkey add" in err


def test_here_registration_with_a_connection_is_kept_even_when_nothing_was_written(world, monkeypatch):
    folder = world.folder_named("newproj")
    monkeypatch.setattr(
        pc, "_write_assignments",
        lambda project, file, values: pc._WriteOutcome("file_tracked_by_git", {}, False),
    )
    feed(monkeypatch, ["", "MY_TOKEN", "y"], [SECRET])

    code = _here(monkeypatch, folder)

    assert code == 0
    assert "MY_TOKEN" in world.disk()
    assert pc.nearest_registered(load_config(), str(folder)) is not None


# -- final fix B (R19): --here never registers a drive root or the home folder ---------------------


def _refusal(capsys):
    err = capsys.readouterr().err
    assert "This folder isn't a Pushkey project yet." in err
    assert "Pushkey won't register a whole drive or your home folder from here. Run: pushkey project add \"" in err


def test_here_refuses_a_drive_root(world, monkeypatch, capsys, tmp_path):
    root = Path(tmp_path.anchor)
    projects_before = pc.registered_projects(load_config())
    asked = feed(monkeypatch, [], [])

    code = _here(monkeypatch, root)

    _refusal(capsys)
    assert code == cli.EXIT_USAGE
    assert asked.lines == [] and asked.secrets == []
    assert pc.registered_projects(load_config()) == projects_before


def test_here_refuses_the_home_folder(world, monkeypatch, capsys):
    home = world.folder_named("fakehome")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    projects_before = pc.registered_projects(load_config())
    asked = feed(monkeypatch, [], [])

    code = _here(monkeypatch, home)

    _refusal(capsys)
    assert code == cli.EXIT_USAGE
    assert asked.lines == [] and asked.secrets == []
    assert pc.registered_projects(load_config()) == projects_before


@pytest.mark.skipif(cli.os.name != "nt", reason="paths are case-insensitive on Windows only")
def test_here_refuses_a_folder_that_only_spells_the_home_folder_differently(world, monkeypatch, capsys):
    home = world.folder_named("fakehome")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path(str(home).upper())))
    feed(monkeypatch, [], [])

    code = _here(monkeypatch, home)

    assert code == cli.EXIT_USAGE
    assert "Pushkey won't register a whole drive" in capsys.readouterr().err


def test_here_decide_still_uses_a_drive_root_that_is_already_registered(world, tmp_path, capsys):
    root = str(Path(tmp_path.anchor))
    registered, _ = pc.register_project(root)

    plan = cli._here_decide(SimpleNamespace(file=None), load_config(), root, False)

    assert plan.register is False
    assert plan.project == registered
    assert "Project  " in capsys.readouterr().out


# -- final fix B (m1): the new-key path checks the target before asking the value ------------------


def test_here_new_key_refuses_a_file_git_tracks_before_asking_the_value(world, monkeypatch, capsys):
    _track_env(world)
    before = world.disk()
    asked = feed(monkeypatch, ["MY_TOKEN"], [SECRET])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_IO
    assert "file_tracked_by_git" in capsys.readouterr().err
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read() == "A=1\n"


def test_here_new_key_refuses_a_variable_another_key_holds_before_asking_the_value(world, monkeypatch, capsys):
    world.put(
        "HOLDER", value="holder-val",
        connections=[{"project": world.project, "file": ".env", "var": "MY_TOKEN", "added": "2026-01-01T00:00:00"}],
        projects=[world.project],
    )
    before = world.disk()
    asked = feed(monkeypatch, ["MY_TOKEN"], [SECRET])

    code = _here(monkeypatch, world.folder)

    assert code == cli.EXIT_USAGE
    assert "var_taken" in capsys.readouterr().err
    assert asked.secrets == []
    assert world.disk() == before
    assert world.read() is None


# -- final fix B (m2): --idle-timeout is checked ---------------------------------------------------------


def test_here_idle_timeout_without_popup_is_a_usage_error(world, monkeypatch, capsys):
    assert _main(monkeypatch, "add", "--here", "--idle-timeout", "5") == 2
    assert "--idle-timeout needs --popup" in capsys.readouterr().err


@pytest.mark.parametrize("seconds", ["0", "-1"])
def test_here_popup_idle_timeout_must_be_more_than_zero(world, monkeypatch, capsys, seconds):
    assert _main(monkeypatch, "add", "--here", "--popup", f"--idle-timeout={seconds}") == 2
    assert "--idle-timeout must be more than 0" in capsys.readouterr().err
