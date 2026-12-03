"""
Pushkey CLI - standalone command-line interface.
No tkinter dependency. Password via PUSHKEY_MASTER env var, --password arg, or prompt.
"""
import argparse
import getpass
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import pushkey_shared as _s
from pushkey_crypto import generate_recovery_code, log_event
import pushkey_connect as _pc
import pushkey_connect_migrate as _pcm
import pushkey_projectfs as _pfs
import pushkey_timedinput as _td
import pushkey_winmenu as _wm
from pushkey_providers import PROVIDERS, detect_provider, days_since, health_status
from pushkey_vault import (
    ConfigUnreadableError, load_config, load_vault, load_vault_with_key, save_vault, save_vault_with_key,
)
from pushkey_health import HealthSidecarError, publish_saved_vault


# ── ANSI colors ───────────────────────────────────────────────────────────────

C_CYAN = "\033[96m"
C_GREEN = "\033[92m"
C_ORANGE = "\033[33m"
C_RED = "\033[91m"
C_WHITE = "\033[97m"
C_DIM = "\033[2m"
C_RESET = "\033[0m"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 10
EXIT_IO = 20
EXIT_CORRUPTION = 30
EXIT_NETWORK = 40
EXIT_INTERRUPTED = 130
CLI_COMMANDS = [
    "add", "get", "list", "rotate", "set-backup", "delete", "status",
    "inject", "import", "connect", "where", "sync", "project",
    "init", "app", "completion", "menu",
]

CLI_ONBOARDING_MARKER = ".cli_onboarding_seen"
PUSHKEY_ASCII_ART = [
    "██████  ██    ██ ███████ ██   ██ ██   ██ ███████ ██    ██",
    "██   ██ ██    ██ ██      ██   ██ ██  ██  ██       ██  ██ ",
    "██████  ██    ██ ███████ ███████ █████   █████     ████  ",
    "██      ██    ██      ██ ██   ██ ██  ██  ██         ██   ",
    "██       ██████  ███████ ██   ██ ██   ██ ███████    ██   ",
]


# ── helpers ──────────────────────────────────────────────────────────────────


def _cli_onboarding_marker_path() -> Path:
    return _s.VAULT_DIR / CLI_ONBOARDING_MARKER


def _has_seen_cli_onboarding() -> bool:
    return _cli_onboarding_marker_path().exists()


def _mark_cli_onboarding_seen() -> Path:
    marker = _cli_onboarding_marker_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("seen\n", encoding="utf-8")
    return marker


def _print_pushkey_ascii_art() -> None:
    for line in PUSHKEY_ASCII_ART:
        print(f"{C_CYAN}{line}{C_RESET}")



def _render_cli_header(first_run: bool, has_vault: bool) -> None:
    _print_pushkey_ascii_art()
    print()
    if first_run:
        print("Pushkey is an encrypted vault for API keys, secrets, and project environment injection.")
        print("Unlock your vault to use the CLI, launch the secure web app, or open the desktop interface.")
        print()
    else:
        print(f"{C_CYAN}=== PUSHKEY CLI ==={C_RESET}")
        print()
    primary = "UNLOCK" if has_vault else "CREATE A VAULT"
    print(f"{C_WHITE}{primary}{C_RESET}  ·  menu numbers or command names both work")
    print()


def _print_pre_unlock_menu(has_vault: bool) -> None:
    rows = [
        ("1", "unlock" if has_vault else "init", "Unlock vault" if has_vault else "Create vault"),
        ("2", "init" if has_vault else "app", "Create vault" if has_vault else "Open web app"),
        ("3", "app" if has_vault else "desktop", "Open web app" if has_vault else "Open desktop app"),
        ("4", "desktop" if has_vault else "help", "Open desktop app" if has_vault else "Help"),
        ("5", "help" if has_vault else "exit", "Help" if has_vault else "Exit"),
    ]
    if not has_vault:
        rows.append(("6", "exit", "Exit"))
    for num, cmd, desc in rows:
        print(f"  {C_CYAN}[{num}] {cmd.ljust(8)}{C_RESET} {desc}")
    print()


def _print_pre_unlock_help(has_vault: bool = True) -> None:
    print(f"{C_WHITE}Basic actions{C_RESET}")
    basics = [
        ("unlock", "enter your master password and open the CLI"),
        ("init", "create a new vault"),
        ("app", "launch the secure local web app"),
        ("desktop", "open the desktop application"),
        ("exit", "leave Pushkey"),
    ]
    if not has_vault:
        basics[0] = ("init", "create your first vault to get started")
    for cmd, desc in basics:
        print(f"  {C_CYAN}{cmd.ljust(8)}{C_RESET} {desc}")
    print()
    print(f"{C_WHITE}After unlock{C_RESET}")
    advanced = [
        ("list", "show vault keys"),
        ("get NAME", "print a key value"),
        ("add NAME [VALUE]", "add a key; --project PATH connects it to an env file"),
        ("connect NAME", "connect a key to a project env file (--project PATH)"),
        ("where NAME", "show where a key is connected"),
        ("sync [NAME]", "rewrite connected env files with current values"),
        ("rotate NAME", "rotate a key value and update its connected files"),
        ("inject [PATH]", "write the keys connected to a project into its env files"),
        ("project add PATH", "register a project folder (master password only)"),
        ("pushkey app", "launch the web app directly from a subcommand"),
    ]
    for cmd, desc in advanced:
        print(f"  {C_CYAN}{cmd.ljust(14)}{C_RESET} {desc}")
    print()


def _desktop_app_candidates() -> list[Path]:
    home = Path.home()
    return [
        home / "OneDrive" / "Desktop" / "Pushkey" / "Pushkey.exe",
        home / "Desktop" / "Pushkey" / "Pushkey.exe",
        home / "OneDrive" / "Desktop" / "Pushkey.exe",
        home / "Desktop" / "Pushkey.exe",
    ]


def _launch_desktop_app() -> None:
    gui = shutil.which("pushkey-gui")
    if gui:
        subprocess.Popen([gui])
        return
    for candidate in _desktop_app_candidates():
        if candidate.exists():
            subprocess.Popen([str(candidate)])
            return
    print("Desktop app not found. Try pushkey-gui or rebuild the desktop app.", file=sys.stderr)
    sys.exit(EXIT_USAGE)


#: The numbered shell shortcuts.
_SHELL_ALIASES = {"1": "add", "2": "get", "3": "inject", "4": "rotate", "5": "projects", "6": "agents", "7": "security", "8": "app"}

#: Shell commands whose value must be typed hidden: the line itself goes to the history file.
_VALUE_COMMANDS = frozenset({"add", "rotate", "set-backup"})

#: Options of those commands that take a value word (that word is not a secret value).
_VALUE_OPTIONS = frozenset({"--project", "--file", "--as", "--notes", "--confirm"})


def _words_carry_value(cmd, rest):
    """True when ``cmd rest...`` has a positional word after the key name, i.e. a typed secret value."""
    cmd = _SHELL_ALIASES.get(cmd, cmd)
    if cmd not in _VALUE_COMMANDS:
        return False
    positionals = 0
    skip_next = False
    literal = False
    for word in rest:
        if skip_next:
            skip_next = False
            continue
        if not literal:
            if word == "--":
                literal = True
                continue
            if word.startswith("-"):
                skip_next = word in _VALUE_OPTIONS
                continue
        positionals += 1
    return positionals > 1


def _line_carries_value(line):
    """True when a shell line (add, rotate or set-backup) has a secret value typed on it.

    One helper serves the refusal and the history filter, so a line is kept out of the
    history file exactly when the shell would refuse to run it.
    """
    try:
        words = _split_shell_line(line.strip())
    except ValueError:
        words = line.split()  # an unparseable line never runs, but it would still reach the history
    if not words:
        return False
    return _words_carry_value(words[0].lower(), words[1:])


def _split_shell_line(line):
    """Split a shell line into words, honouring quotes (a path with spaces: ``project add "My App"``).

    On Windows the split is not POSIX so backslashes in paths survive; that mode keeps the
    quote characters in the word, so one matching pair around a word is stripped here.
    Raises ValueError for an unbalanced quote.
    """
    posix = os.name != "nt"
    words = shlex.split(line, posix=posix)
    if posix:
        return words
    return [w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "\"'" else w for w in words]


def _run_repl_session(vault, password, vault_key=None, scopes=None):
    history_file = _s.VAULT_DIR / ".cli_history"
    rl = _setup_readline(vault, history_file)

    print()
    _render_dashboard(vault)
    _render_stale_warnings(vault, password, vault_key, scopes)
    print()

    app_proc = None
    prompt = f"{C_CYAN}pushkey{C_RESET}> "

    try:
        while True:
            try:
                line = input(prompt)
            except EOFError:
                print()
                break
            except KeyboardInterrupt:
                print()
                continue

            line = line.strip()
            if not line:
                continue
            if _line_carries_value(line):
                _forget_line(rl, line)

            try:
                parts = _split_shell_line(line)
            except ValueError as error:
                print(f"{C_RED}Could not parse that line: {error}{C_RESET}")
                continue
            if not parts:
                continue
            cmd = parts[0].lower()
            rest = parts[1:]
            app_proc = _handle_repl_command(cmd, rest, vault, password, vault_key, app_proc, scopes)
            if app_proc is False:
                break
    finally:
        _save_history(rl, history_file)
        if app_proc and app_proc is not False and app_proc.poll() is None:
            try:
                app_proc.terminate()
            except Exception:
                pass


def _unlock_into_repl(args) -> None:
    vault, password, vault_key, scopes = _open_vault(args)
    _mark_cli_onboarding_seen()
    _run_repl_session(vault, password, vault_key, scopes)


def _dispatch_pre_unlock_command(command: str, args, has_vault: bool) -> bool:
    normalized = (command or "").strip().lower()
    aliases = {
        "1": "unlock" if has_vault else "init",
        "2": "init" if has_vault else "app",
        "3": "app" if has_vault else "desktop",
        "4": "desktop" if has_vault else "help",
        "5": "help" if has_vault else "exit",
        "6": "exit",
    }
    normalized = aliases.get(normalized, normalized)
    if normalized in {"exit", "quit"}:
        return False
    if normalized in {"unlock", "login"}:
        _unlock_into_repl(args)
        return True
    if normalized in {"init", "create", "new"}:
        init_password = os.environ.get("PUSHKEY_MASTER") or getattr(args, "password", None)
        _cmd_init(None, password=init_password)
        return True
    if normalized in {"app", "web"}:
        _cmd_app(blocking=False)
        return True
    if normalized in {"desktop", "gui"}:
        _launch_desktop_app()
        return True
    if normalized in {"help", "?"}:
        _print_pre_unlock_help(has_vault)
        return True
    print(f"{C_RED}Unknown option. Type help.{C_RESET}")
    return True


def _pre_unlock_shell(args) -> None:
    _s.ensure_vault_dir()
    first_run = not _has_seen_cli_onboarding()
    has_vault = _s.VAULT_FILE.exists()
    if first_run:
        _mark_cli_onboarding_seen()
    while True:
        _render_cli_header(first_run, has_vault)
        _print_pre_unlock_menu(has_vault)
        try:
            command = input(f"{C_CYAN}pushkey setup{C_RESET}> ")
        except EOFError:
            print()
            break
        except KeyboardInterrupt:
            print()
            continue
        if not _dispatch_pre_unlock_command(command, args, has_vault):
            break
        first_run = False
        has_vault = _s.VAULT_FILE.exists()
        print()

class _PlainPrompts:
    """The prompts every command asks through: plain getpass and input, looked up at call time."""

    def secret(self, prompt):
        return getpass.getpass(prompt)

    def line(self, prompt):
        return input(prompt)


_PROMPTS = _PlainPrompts()


class _TimedPrompts:
    """The prompts of ``add --here --popup``: hidden or visible, each given up after ``timeout`` idle seconds."""

    def __init__(self, timeout):
        self.timeout = timeout

    def secret(self, prompt):
        value = _td.read_line(prompt, hidden=True, timeout=self.timeout)
        if _td.flush_keys():
            print("Extra pasted text was discarded.")
        return value

    def line(self, prompt):
        return _td.read_line(prompt, hidden=False, timeout=self.timeout)


def _get_password(args):
    pw = os.environ.get("PUSHKEY_MASTER") or getattr(args, "password", None)
    if pw:
        return pw
    try:
        return _PROMPTS.secret("Master password: ")
    except (EOFError, KeyboardInterrupt):
        print("Aborted.", file=sys.stderr)
        sys.exit(1)


def _get_agent_token(args):
    return getattr(args, "token", None) or os.environ.get("PUSHKEY_AGENT_TOKEN")


def _open_vault_with_token(token_value):
    """Unlock via a scoped agent token instead of the master password.

    Mirrors pushkey_mcp.py's _unlock_with_token: the vault key is unwrapped
    from the token (never the master password), so writes go through
    save_vault_with_key rather than save_vault -- see _save_vault_for_session.
    Returns (vault, password, vault_key, scopes) with password=None, the
    session-less signal that this credential cannot re-derive the password slot.
    """
    import pushkey_agent_tokens as _at
    vault_key, scopes, err = _at.authenticate_token(token_value)
    if vault_key is None:
        print(f"Error: {err or 'invalid or expired agent token'}", file=sys.stderr)
        sys.exit(EXIT_AUTH)
    vault, vk = load_vault_with_key(vault_key)
    if vault is None:
        print(
            "Error: agent token could not decrypt vault (stale after a master password change?)",
            file=sys.stderr,
        )
        sys.exit(EXIT_AUTH)
    return vault, None, vk, scopes


def _notice_names(config, paths):
    """Registered project names for notice entries that are folder paths (names pass through)."""
    return [_project_label(config, p) if isinstance(p, str) and os.path.isabs(p) else str(p) for p in paths]


def _print_connect_notice():
    """Print the one-time migration notice (names only) to stderr until it is dismissed.

    stderr, not stdout: a command like ``list --json`` or ``get NAME`` must keep its stdout
    clean for a script to read.
    """
    try:
        config = load_config()
    except Exception:
        return
    notice = config.get("connect_notice") if isinstance(config, dict) else None
    if not isinstance(notice, dict):
        return
    lines = []
    every = notice.get("every_key_projects") or []
    if every:
        lines.append(
            "These projects had no list of keys in the old setup, so no key was connected to them: "
            + ", ".join(_notice_names(config, every))
            + ". Connect keys with: pushkey connect NAME --project PATH"
        )
    skipped = notice.get("env_skipped") or []
    if skipped:
        lines.append(
            "Not connected because the key and project environments differ: "
            + ", ".join(f"{pair[1]} ({pair[0]})" for pair in skipped if isinstance(pair, (list, tuple)) and len(pair) == 2)
        )
    unusable = notice.get("unusable") or []
    if unusable:
        lines.append("Projects without a usable folder, left unregistered: " + ", ".join(map(str, unusable)))
    unregistered = notice.get("unregistered") or []
    if unregistered:
        lines.append(
            "Keys that list a folder that is not a registered project: "
            + ", ".join(f"{pair[0]} ({Path(str(pair[1])).name})" for pair in unregistered if isinstance(pair, (list, tuple)) and len(pair) == 2)
        )
    if not lines:
        return
    print("Pushkey moved your projects to the new project store.", file=sys.stderr)
    for line in lines:
        print(f"  {line}", file=sys.stderr)
    print("Dismiss with: pushkey project dismiss-notice", file=sys.stderr)


def _after_master_unlock(vault, password, vault_key):
    """Migrate the project store once and show the notice; never blocks the unlock."""
    try:
        _pcm.ensure_migrated(vault_key=vault_key, password=password, target=vault)
    except Exception as error:
        code = (
            error.code if isinstance(error, _pc.ConnectError)
            else str(error) if isinstance(error, ConfigUnreadableError)
            else type(error).__name__
        )
        print(f"Warning: project store not migrated ({code}); project features may refuse.", file=sys.stderr)
    _print_connect_notice()


def _open_vault(args, tries: int = 1):
    token = _get_agent_token(args)
    if token:
        return _open_vault_with_token(token)
    prompted = not (os.environ.get("PUSHKEY_MASTER") or getattr(args, "password", None))
    attempt = 1
    while True:
        password = _get_password(args)
        if password.startswith("pk_agent_"):
            return _open_vault_with_token(password)
        _s.ensure_vault_dir()
        vault, vault_key = load_vault(password)
        if vault is not None:
            break
        if not prompted or attempt >= tries:
            print("Error: wrong master password", file=sys.stderr)
            sys.exit(EXIT_AUTH)
        print("Wrong master password. Try again.")
        attempt += 1
    _after_master_unlock(vault, password, vault_key)
    return vault, password, vault_key, None


def _save_vault_for_session(vault, password, vault_key):
    """Persist vault changes for either auth path.

    Agent-token sessions never hold the master password (password is None),
    so they write through the raw-key path -- save_vault would otherwise
    require re-deriving the password slot with a password we were never given.
    """
    if password is not None:
        save_vault(vault, password, vault_key=vault_key)
    else:
        save_vault_with_key(vault, vault_key)


_COMMAND_SCOPES = {
    "add": ("write",),
    "get": ("read",),
    "list": ("read",),
    "rotate": ("write",),
    "set-backup": ("write",),
    "delete": ("write",),
    "status": ("read",),
    "inject": ("inject",),
    "import": ("write",),
    "connect": ("write", "inject"),
    "where": ("read",),
    "sync": ("inject",),
}

#: Commands only a master-password session may run. No token can hold this "scope",
#: so a token is refused by the same check that refuses a missing one.
_MASTER_ONLY = ("master-password",)
_MASTER_ONLY_COMMANDS = frozenset({"project"})


def _scopes_needed(command, args=None):
    """The scopes ``command`` needs: a tuple, ``_MASTER_ONLY``, or None for an unmapped command.

    ``add`` with ``--project`` also connects (writes the env file), so it needs inject
    too; ``inject --all`` connects every key and is master-password only.
    """
    if command in _MASTER_ONLY_COMMANDS:
        return _MASTER_ONLY
    needed = _COMMAND_SCOPES.get(command)
    if needed is None:
        return None
    if command == "add" and (getattr(args, "project", None) or getattr(args, "here", False)):
        return ("write", "inject")
    if command == "inject" and getattr(args, "all", False):
        return _MASTER_ONLY
    return needed


def _scope_problem(command, needed, scopes):
    """Why a token session may not run ``command``, or None when it may (or is a master session)."""
    if scopes is None:
        return None
    if needed is None:
        return f"Error: '{command}' is not available to agent tokens"
    if needed == _MASTER_ONLY:
        return f"Error: '{command}' requires master-password unlock (agent tokens cannot run it)"
    missing = [scope for scope in needed if scope not in scopes]
    if not missing:
        return None
    have = ", ".join(scopes) or "none"
    noun = "scope" if len(missing) == 1 else "scopes"
    listed = ", ".join(f"'{scope}'" for scope in missing)
    return f"Error: agent token missing required {noun} {listed} for '{command}' (token has: {have})"


def _require_command_scope(command, scopes, args=None):
    """Exit with EXIT_AUTH if an agent token may not run a command.

    scopes is None for master-password sessions (full access, unchanged
    behavior); a list for agent-token sessions, checked against
    _COMMAND_SCOPES the same way pushkey_mcp.py's _require_scope gates tools.
    The gate fails closed: a command that is not in the table is refused.
    """
    problem = _scope_problem(command, _scopes_needed(command, args), scopes)
    if problem:
        print(problem, file=sys.stderr)
        sys.exit(EXIT_AUTH)


_ENV_LINE = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$')


# ── commands ──────────────────────────────────────────────────────────────────

def _save_and_publish(vault, password, *, vault_key=None, recovery_code=None):
    if password is None:
        # Agent-token session: no master password, write through the raw key path.
        _save_vault_for_session(vault, password, vault_key)
    else:
        save_vault(vault, password, vault_key=vault_key, recovery_code=recovery_code)
    try:
        publish_saved_vault(vault)
        return None
    except HealthSidecarError:
        print("health_publication_failed", file=sys.stderr)
        return "health_publication_failed"


# ── connect helpers ───────────────────────────────────────────────────────────

_CORE_ERRORS = (_pc.ConnectError, ConfigUnreadableError, _pfs.ProjectPathError)

_FILE_TRACKED_SENTENCE = "this file is committed to git; Pushkey will not write secrets into it"
_REGISTER_HINT = "Register it first: pushkey project add PATH"

#: Hints appended to the code in an error line.
_ERROR_HINTS = {
    "migration_pending": "Open Pushkey with your master password once to finish migrating projects.",
    "project_not_registered": _REGISTER_HINT,
    "file_tracked_by_git": _FILE_TRACKED_SENTENCE,
}

#: Exit code per ConnectError code (anything else is EXIT_ERROR).
_ERROR_EXITS = {
    "project_not_registered": EXIT_USAGE,
    "key_not_found": EXIT_USAGE,
    "connection_not_found": EXIT_USAGE,
    "invalid_var": EXIT_USAGE,
    "key_exists": EXIT_USAGE,
    "var_taken": EXIT_USAGE,
    "project_exists": EXIT_USAGE,
    "project_limit": EXIT_USAGE,
    "confirmation_required": EXIT_USAGE,
    "file_tracked_by_git": EXIT_IO,
    "invalid_env_file": EXIT_IO,
    "read_failed": EXIT_IO,
    "backup_failed": EXIT_IO,
    "migration_pending": EXIT_ERROR,
    "vault_changed": EXIT_ERROR,
    "vault_unavailable": EXIT_ERROR,
}

#: Core errors that mean the whole store is unusable: a loop over keys stops on them.
_STORE_LEVEL_CODES = frozenset({"migration_pending", "project_not_registered", "vault_changed", "vault_unavailable"})


def _describe_core_error(error):
    """``(one line, exit code)`` for an error the connect core raises. Never a value."""
    if isinstance(error, _pfs.ProjectPathError):
        return f"Error: {error.reason}", EXIT_USAGE
    if isinstance(error, ConfigUnreadableError):
        code = str(error) if str(error) in ("config_unreadable", "config_busy") else "config_unreadable"
        return f"Error: {code}", EXIT_IO
    code = error.code
    line = f"Error: {code}"
    needs = error.detail.get("needs")
    if code == "confirmation_required" and needs:
        line += ": needs " + ", ".join(needs)
    elif code in ("key_not_found", "key_exists") and error.detail.get("key"):
        line += f": {error.detail['key']}"
    elif code == "var_taken" and error.detail.get("key"):
        line += f": the variable is used by {error.detail['key']} in that file"
    elif code in _ERROR_HINTS:
        line += f": {_ERROR_HINTS[code]}"
    return line, _ERROR_EXITS.get(code, EXIT_ERROR)


def _connect_error_exit(error):
    """Print one line for a core error to stderr and exit with its code."""
    line, code = _describe_core_error(error)
    print(line, file=sys.stderr)
    sys.exit(code)


def _core_credentials(vault, password, vault_key):
    """What the connect core is given: the session's vault key and password (None for a token)."""
    return {"vault_key": vault_key, "password": password, "target": vault}


def _core_actor(password):
    """The name the audit log carries for this session."""
    return "cli" if password is not None else "cli agent-token"


def _abs_project(path):
    return str(Path(path).expanduser().resolve())


def _same_path(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _connect_config():
    """The project config for a connect command (strict), refusing a store not migrated yet."""
    config = load_config(strict=True)
    if not _pc.is_migrated(config):
        raise _pc.ConnectError("migration_pending")
    return config


def _project_label(config, path):
    """The registered name of a project folder (its folder name when it has none)."""
    for key, record in _pc.registered_projects(config).items():
        if _same_path(key, path):
            name = record.get("name") if isinstance(record, dict) else None
            if isinstance(name, str) and name:
                return name
    return Path(path).name or path


def _project_is_registered(config, path):
    return any(_same_path(key, path) for key in _pc.registered_projects(config))


def _connections_of(entry):
    rows = entry.get("connections") if isinstance(entry, dict) else None
    return [
        c for c in (rows if isinstance(rows, list) else [])
        if isinstance(c, dict) and all(isinstance(c.get(k), str) for k in ("project", "file", "var"))
    ]


def _ask_yes(prompt):
    try:
        return _PROMPTS.line(prompt).strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _ask_yes_default_yes(prompt):
    try:
        return _PROMPTS.line(prompt).strip().lower() in ("", "y")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


_EXTRA_CONFIRM_PROMPTS = {
    "env_mismatch": "This key is for another environment. Continue? [y/N] ",
    "public_prefix": "This name is bundled into browser code. Continue? [y/N] ",
}


def _confirm_connection(args, preview):
    """Show what a connect will do and collect the confirmations it needs.

    Returns the list of accepted extra confirmations to hand to the core, or None
    when the person declined. ``--yes`` covers only the plain "Confirm?" question:
    ``env_mismatch`` and ``public_prefix`` are asked for one by one, and a
    non-interactive run needs ``--confirm env_mismatch`` / ``--confirm public_prefix``.
    """
    print(preview.line)
    given = set(getattr(args, "confirm", None) or [])
    missing = [code for code in preview.needs_confirm if code not in given]
    yes = bool(getattr(args, "yes", False))
    accepted = sorted(given.intersection(preview.needs_confirm))
    if not _stdin_is_interactive():
        if missing or not yes:
            needed = [f"--confirm {code}" for code in missing] + ([] if yes else ["--yes"])
            print(
                "Error: this needs a confirmation and there is no terminal to ask on; pass "
                + " ".join(needed),
                file=sys.stderr,
            )
            sys.exit(EXIT_USAGE)
        return accepted
    if not yes and not _ask_yes("Confirm? [y/N] "):
        print("Cancelled.")
        return None
    for code in missing:
        if not _ask_yes(_EXTRA_CONFIRM_PROMPTS.get(code, f"{code}. Continue? [y/N] ")):
            print("Cancelled.")
            return None
        accepted.append(code)
    return accepted


def _print_connect_result(result):
    """The outcome line of a connect (and any warning); a file that was not written is no error."""
    if result.written:
        print(f"Connected and written to {result.file}")
    else:
        print(f"Connected, not written: {result.reason}")
        if result.reason == "file_tracked_by_git":
            print(_FILE_TRACKED_SENTENCE)
        elif result.reason == "project_not_registered":
            print(_REGISTER_HINT)
    for warning in (result.health_warning, result.warning):
        if warning:
            print(warning, file=sys.stderr)


def _connect_flow(args, vault, password, vault_key, name, value=None, notes=""):
    """Preview, confirm and connect ``name`` (``value`` adds a new key): the add/connect commands."""
    project = _abs_project(args.project)
    file = getattr(args, "file", None)
    var = getattr(args, "as_var", None)
    try:
        config = _connect_config()
        preview = _pc.preview(vault, config, key_name=name, project=project, file=file, var=var, value=value)
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    confirmed = _confirm_connection(args, preview)
    if confirmed is None:
        return
    try:
        result = _pc.connect(
            key_name=name, project=project, file=file, var=var, value=value, notes=notes,
            confirmed=confirmed, write=True, actor=_core_actor(password),
            **_core_credentials(vault, password, vault_key),
        )
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    _print_connect_result(result)
    return result


def _clean_folder_arg(raw):
    """The folder as Explorer hands it over: ``"D:\\"`` arrives as ``D:"`` (the quote was escaped)."""
    path = raw[:-1] if raw.endswith('"') else raw
    if re.fullmatch(r"[A-Za-z]:", path):
        return path + "\\"
    return path


@dataclass
class _HerePlan:
    folder: str
    project: Optional[str]
    sub: str
    register: bool
    deferred: bool


def _refuse_registering(folder):
    print(
        f'Registering a folder needs the master password. Run: pushkey project add "{folder}"',
        file=sys.stderr,
    )
    sys.exit(EXIT_AUTH)


def _is_drive_or_home(folder):
    """True for a drive root (or share root) and for the user's home folder."""
    path = Path(folder)
    if path.parent == path or (path.anchor and path == Path(path.anchor)):
        return True
    try:
        home = Path.home()
        return os.path.normcase(str(path.resolve())) == os.path.normcase(str(home.resolve()))
    except (OSError, RuntimeError):
        return False


def _require_project_room(config):
    """Before any question or password: a full plan says so in plain words and exits 2."""
    registered = list(_pc.registered_projects(config))
    if _pc.pushkey_tiers.within_limit("max_projects", len(registered)):
        return
    limit = _pc.pushkey_tiers.tier_limits().get("max_projects")
    names = ", ".join(f'"{_project_label(config, path)}"' for path in registered)
    plural = "" if limit == 1 else "s"
    verb = "is" if len(registered) == 1 else "are"
    print(
        f"Your {_pc.pushkey_tiers.current_tier()} plan allows {limit} project{plural}, "
        f"and {names} {verb} registered already.",
        file=sys.stderr,
    )
    print(
        "To use this folder, upgrade, or unregister a project first (its keys stay in the vault): "
        f'pushkey project remove "{registered[0]}"',
        file=sys.stderr,
    )
    sys.exit(EXIT_USAGE)


def _here_decide(args, config, folder, token):
    """Spec 5.2 step 2: which project the folder belongs to, asking what must be asked."""
    folder_name = Path(folder).name or folder
    found = _pc.nearest_registered(config, folder)
    if found is None and _is_drive_or_home(folder):
        print("This folder isn't a Pushkey project yet.", file=sys.stderr)
        print(
            "Pushkey won't register a whole drive or your home folder from here. "
            f'Run: pushkey project add "{folder}"',
            file=sys.stderr,
        )
        sys.exit(EXIT_USAGE)
    if found is None:
        print("This folder isn't a Pushkey project yet.")
        if token:
            _refuse_registering(folder)
        _require_project_room(config)
        if not _ask_yes_default_yes(f'Register it as "{folder_name}"? [Y/n] '):
            print("Cancelled.")
            sys.exit(EXIT_ERROR)
        return _HerePlan(folder, folder, "", True, False)
    project, sub = found
    name = _project_label(config, project)
    if not sub:
        print(f"Project  {name}")
        return _HerePlan(folder, project, "", False, False)
    file = getattr(args, "file", None) or _pc.default_target_file(config, project, folder)
    print(f"This is inside project {name}.")
    print(f"  1  Save to {name} ({file})")
    print(f"  2  Make {folder_name} its own project")
    while True:
        try:
            answer = _PROMPTS.line("Choose [1]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            print("Cancelled.")
            sys.exit(EXIT_ERROR)
        if answer in ("", "1"):
            return _HerePlan(folder, project, sub, False, False)
        if answer == "2":
            if token:
                _refuse_registering(folder)
            _require_project_room(config)
            return _HerePlan(folder, folder, "", True, False)
        print("Enter 1 or 2.")


def _here_resolve(args):
    """Header and project lookup for ``add --here``; runs before the vault is unlocked."""
    raw = getattr(args, "folder", None)
    raw = _clean_folder_arg(raw) if raw else os.getcwd()
    try:
        folder = _pfs.canonical_project_path(os.path.abspath(os.path.expanduser(raw)))
    except _pfs.ProjectPathError as error:
        _connect_error_exit(error)
    print(f"Folder   {folder}")
    try:
        config = _connect_config()
    except _CORE_ERRORS as error:
        if isinstance(error, _pc.ConnectError) and error.code == "migration_pending":
            return _HerePlan(folder, None, "", False, True)
        _connect_error_exit(error)
    return _here_decide(args, config, folder, bool(_get_agent_token(args)))


def _pick_name(vault, project, file):
    names = _pc.names_to_fill(vault, project, file)
    if names:
        folder = Path(project, *_pfs.validate_env_relpath(file).split("/")[:-1])
        templates = [t for t in _pc._TEMPLATE_FILES if (folder / t).is_file()] or [_pc._TEMPLATE_FILES[0]]
        print(f"Not filled in yet (from {', '.join(templates)}):")
        for number, name in enumerate(names, 1):
            print(f"  {number}  {name}")
        prompt = "Key name [1]: "
    else:
        prompt = "Key name: "
    try:
        answer = _PROMPTS.line(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print("Aborted.", file=sys.stderr)
        sys.exit(EXIT_ERROR)
    if not answer:
        if names:
            return names[0]
        print("Error: the key name cannot be empty", file=sys.stderr)
        sys.exit(EXIT_USAGE)
    if names and answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(names):
        return names[int(answer) - 1]
    return answer


def _ask_value(name, prompt=None):
    """The hidden value of a key; an empty one is an error."""
    try:
        value = _PROMPTS.secret(prompt or f"Value for {name} (hidden): ")
    except (EOFError, KeyboardInterrupt):
        print("Aborted.", file=sys.stderr)
        sys.exit(EXIT_ERROR)
    if not value:
        print("Error: the value cannot be empty", file=sys.stderr)
        sys.exit(EXIT_USAGE)
    return value


_SAVED_WITH_WARNINGS = object()


def _add_here(args, vault, password, vault_key, scopes):
    """``add --here``: spec 5.2 steps 2 (when deferred) and 4-9. True when the env file holds the value."""
    plan = getattr(args, "here_plan", None) or _here_resolve(args)
    if plan.deferred:
        try:
            config = _connect_config()
        except _CORE_ERRORS as error:
            _connect_error_exit(error)
        plan = _here_decide(args, config, plan.folder, scopes is not None)
        args.here_plan = plan
    project = plan.project
    if plan.register:
        if scopes is not None:
            _refuse_registering(plan.folder)
        try:
            project, _record = _pc.register_project(plan.folder)
        except _CORE_ERRORS as error:
            _connect_error_exit(error)
        # R21: a folder registered by this run that saves nothing is not left registered.
        try:
            outcome = _add_here_save(args, vault, password, vault_key, scopes, plan, project)
        except BaseException:
            _undo_registration(project, plan.folder, password, vault_key)
            raise
        if outcome is not True and outcome is not _SAVED_WITH_WARNINGS:
            _undo_registration(project, plan.folder, password, vault_key)
        return outcome
    return _add_here_save(args, vault, password, vault_key, scopes, plan, project)


def _forget_registration(project):
    """Remove only the config record: a key's older allowlist link to the folder stays (final re-review N1)."""

    def remove(config):
        key = _pc._find_registered(_pc.registered_projects(config), project)
        if key is not None:
            del config["projects"][key]

    _pc.pushkey_vault.update_config(remove)


def _undo_registration(project, folder, password, vault_key):
    """Unregister a folder this run registered, unless a key is connected to it by now; never raises."""
    try:
        fresh = _pc._reload(vault_key, password)
        if any(
            _same_path(conn["project"], project)
            for entry in fresh.values()
            for conn in _connections_of(entry)
        ):
            return
        _forget_registration(project)
    except Exception as error:
        code = error.code if isinstance(error, _pc.ConnectError) else type(error).__name__
        print(f"Could not undo registering {folder}: {code}", file=sys.stderr)


def _connect_outcome(result):
    """What a connect here means for ``_add_here``: True, ``_SAVED_WITH_WARNINGS`` or False (not written)."""
    if result is None or not result.written:
        return False
    return _SAVED_WITH_WARNINGS if (result.health_warning or result.warning) else True


def _add_here_save(args, vault, password, vault_key, scopes, plan, project):
    """The part of ``add --here`` after the project is known: name, checks, value, connect."""
    try:
        config = _connect_config()
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    if plan.register:
        print(f"Project  {_project_label(config, project)}")
    file = getattr(args, "file", None) or _pc.default_target_file(config, project, plan.folder)
    typed = (args.name or _pick_name(vault, project, file)).strip()
    if not typed:
        print("Error: the key name cannot be empty", file=sys.stderr)
        sys.exit(EXIT_USAGE)
    key = typed.upper()
    if args.as_var is None:
        args.as_var = typed if typed != key else None
    var = args.as_var or key
    if not _pc._VAR_NAME.fullmatch(var):
        _connect_error_exit(_pc.ConnectError("invalid_var", {"var": var}))
    args.project = project
    args.file = file
    if key in vault:
        return _existing_key_flow(args, vault, password, vault_key, key, var, project, file, scopes=scopes)
    try:
        # Every refusal that needs no value (var_taken, a file git tracks, a bad path) comes before the prompt.
        _pc.preview(vault, config, key_name=key, project=project, file=file, var=var, value="")
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    value = _ask_value(key)
    result = _connect_flow(args, vault, password, vault_key, key, value=value, notes=args.notes or "")
    return _connect_outcome(result)


def _existing_key_flow(args, vault, password, vault_key, key, var, project, file, *, scopes=None):
    """``add --here`` for a name already in the vault: connect it, replace it, save a separate key or cancel."""
    try:
        config = _connect_config()
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    print(f"{key} is already in the vault.")
    for conn in _connections_of(vault.get(key)):
        print(f"Used in  {_project_label(config, conn['project'])}  {conn['file']}")
    print("  1  Connect the saved key here (no typing)")
    print("  2  Replace its value everywhere it's used, and connect it here")
    print("  3  Save a separate key for this project (asks for a vault name)")
    print("  4  Cancel")
    while True:
        try:
            answer = _PROMPTS.line("Choice [1]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            print("Cancelled.")
            return False
        if answer in ("", "1", "2", "3", "4"):
            answer = answer or "1"
            break
        print("Enter 1, 2, 3 or 4.")
    if answer == "4":
        print("Cancelled.")
        return False
    args.as_var = var
    if answer == "2":
        return _replace_and_connect(args, vault, password, vault_key, key, var, project, file, config, scopes=scopes)
    if answer == "1":
        result = _connect_flow(args, vault, password, vault_key, key, value=None)
        return _connect_outcome(result)
    label = re.sub(r"[^A-Z0-9]", "_", _project_label(config, project).upper())
    default = f"{key}_{label}"
    try:
        typed = _PROMPTS.line(f"Vault name [{default}]: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        print("Cancelled.")
        return False
    new_name = (typed or default).upper()
    if not _pc._VAR_NAME.fullmatch(new_name):
        _connect_error_exit(_pc.ConnectError("invalid_var", {"var": new_name}))
    if new_name in vault:
        _connect_error_exit(_pc.ConnectError("key_exists", {"key": new_name}))
    try:
        # Every refusal that needs no value (var_taken, a file git tracks, a bad path) comes before the prompt.
        _pc.preview(vault, config, key_name=new_name, project=project, file=file, var=var, value="")
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    value = _ask_value(new_name)
    result = _connect_flow(args, vault, password, vault_key, new_name, value=value, notes=args.notes or "")
    return _connect_outcome(result)


def _replace_and_connect(args, vault, password, vault_key, key, var, project, file, config, *, scopes=None):
    """Choice 2: one new value for the key everywhere it is used, and connect it here.

    Every refusal that needs no value comes before the hidden prompt; nothing is saved
    or written until every question has been answered "y".
    """
    connections = _connections_of(vault.get(key))
    here = any(_pc._matches(conn, project, file, var) for conn in connections)
    if not here:
        try:
            _pc.preview(vault, config, key_name=key, project=project, file=file, var=var)
        except _CORE_ERRORS as error:
            _connect_error_exit(error)
    value = _ask_value(key, f"New value for {key} (hidden): ")
    preview = None
    if not here:
        try:
            preview = _pc.preview(vault, config, key_name=key, project=project, file=file, var=var, value=value)
        except _CORE_ERRORS as error:
            _connect_error_exit(error)
        print(preview.line)
    if connections:
        print("Will update:")
        for conn in connections:
            print(f"  {_project_label(config, conn['project'])}  {conn['file']}")
    if not _ask_yes("Replace and update these files? [y/N] "):
        print("Cancelled.")
        return False
    confirmed = []
    for code in (preview.needs_confirm if preview is not None else []):
        if not _ask_yes(_EXTRA_CONFIRM_PROMPTS.get(code, f"{code}. Continue? [y/N] ")):
            print("Cancelled.")
            return False
        confirmed.append(code)
    try:
        warning = _commit_rotation(vault, password, vault_key, key, value)
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    log_event(f"cli: rotated {key}")
    print(f"Rotated {key}")
    if warning:
        print(warning, file=sys.stderr)
    results = _after_value_change(key, vault, password, vault_key, scopes)
    if results is None:
        results = []
        undone = True
    else:
        undone = bool(warning)

    def mine(row):
        return _pc._matches({"project": row.project, "file": row.file, "var": row.var}, project, file, var)

    undone = undone or any(
        (not r.written and not mine(r)) or r.health_warning or r.warning for r in results
    )
    if here:
        if not any(r.written and mine(r) for r in results):
            return False
        return _SAVED_WITH_WARNINGS if undone else True
    try:
        result = _pc.connect(
            key_name=key, project=project, file=file, var=var, confirmed=confirmed,
            write=True, actor=_core_actor(password), **_core_credentials(vault, password, vault_key),
        )
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    _print_connect_result(result)
    outcome = _connect_outcome(result)
    return _SAVED_WITH_WARNINGS if outcome is True and undone else outcome


def _after_value_change(name, vault, password, vault_key, scopes, indent=""):
    """Bring a key's connected files up to date after its value changed.

    A session that may inject syncs; a token without ``inject`` lists the connections it
    could not write. The value is already saved when this runs, so a sync that cannot
    start is one warning line, never an error (a retry would rotate twice). Returns the
    sync rows, ``[]`` for a token without ``inject``, and None when the sync raised.
    """
    if scopes is not None and "inject" not in scopes:
        try:
            config = load_config()
        except Exception:
            config = {}
        for conn in _connections_of(vault.get(name)):
            print(f"{indent}Not updated (token lacks inject): {_project_label(config, conn['project'])} {conn['file']}")
        return []
    try:
        config = _connect_config()
        results = _pc.sync(key_name=name, actor=_core_actor(password), **_core_credentials(vault, password, vault_key))
    except Exception as error:  # the value is saved: never turn this into a failure
        code = (
            error.code if isinstance(error, _pc.ConnectError)
            else str(error) if isinstance(error, ConfigUnreadableError)
            else type(error).__name__
        )
        print(
            f"{indent}Warning: {name} was rotated but its connected files were not updated ({code}). "
            f"Retry with: pushkey sync {name}",
            file=sys.stderr,
        )
        return None
    for result in results:
        label = _project_label(config, result.project)
        if not result.written:
            print(f"{indent}Not updated: {label} {result.file} ({result.reason})")
        elif result.change != "none":
            print(f"{indent}Updated {label} {result.file}")
        for warning in (result.health_warning, result.warning):
            if warning:
                print(warning, file=sys.stderr)
    return results


def _commit_rotation(vault, password, vault_key, name, new_value):
    """Replace a key's value through the core (reload, history, save); returns its health warning."""
    def apply(fresh):
        entry = fresh.get(name)
        if not isinstance(entry, dict):
            raise _pc.ConnectError("key_not_found", {"key": name})
        _pc.replace_value(entry, new_value)

    saved = _pc.commit(apply, **_core_credentials(vault, password, vault_key))
    return saved.health_warning


def cmd_add(args, vault, password, vault_key=None, scopes=None):
    if getattr(args, "here", False):
        return _add_here(args, vault, password, vault_key, scopes)
    name = args.name.upper()
    if name in vault:
        print(f"Error: '{name}' already exists. Use 'rotate' to update.", file=sys.stderr)
        sys.exit(EXIT_USAGE)
    value = args.value
    if value is None:
        value = _ask_value(name)
    if getattr(args, "project", None):
        return _connect_flow(args, vault, password, vault_key, name, value=value, notes=args.notes or "")
    provider = detect_provider(name, value)
    now = datetime.now().isoformat()
    vault[name] = {
        "value": value,
        "created": now,
        "rotated": None,
        "provider": provider,
        "env": "all",
        "projects": [],
        "notes": args.notes or "",
        "rotation_count": 0,
    }
    warning = _save_and_publish(vault, password, vault_key=vault_key)
    log_event(f"cli: added {name}")
    suffix = f" [{provider}]" if provider else ""
    print(f"Added {name}{suffix}")
    print("Saved in the vault")
    if warning:
        print(warning, file=sys.stderr)


def cmd_get(args, vault, password, vault_key=None):
    name = args.name.upper()
    if name not in vault:
        print(f"Error: '{name}' not found", file=sys.stderr)
        sys.exit(EXIT_USAGE)
    value = vault[name]["value"]
    if args.clip:
        try:
            import pyperclip
            pyperclip.copy(value)
            print(f"{name} copied to clipboard")
        except ImportError:
            print("Error: install pyperclip for --clip support:  pip install pyperclip", file=sys.stderr)
            sys.exit(1)
    else:
        print(value)


def cmd_list(args, vault, password, vault_key=None):
    rows = []
    for name, info in sorted(vault.items()):
        status = health_status(info)
        if args.status and status != args.status:
            continue
        age = days_since(info.get("rotated") or info.get("created"))
        age_str = f"{int(age)}d" if age != float("inf") else "?"
        rows.append({
            "name": name,
            "provider": info.get("provider") or "—",
            "age": age_str,
            "status": status,
            "env": info.get("env", "all"),
        })

    if args.json:
        print(json.dumps(rows, indent=2))
        return

    if not rows:
        print("No keys found.")
        return

    w_name = max(len(r["name"]) for r in rows)
    w_prov = max(len(r["provider"]) for r in rows)
    icon = {"healthy": "✓", "warning": "!", "critical": "✗"}
    header = f"{'NAME':<{w_name}}  {'PROVIDER':<{w_prov}}  {'AGE':>6}  STATUS"
    print(header)
    print("─" * len(header))
    for r in rows:
        print(f"{r['name']:<{w_name}}  {r['provider']:<{w_prov}}  {r['age']:>6}  {icon.get(r['status'], '?')} {r['status']}")


def cmd_rotate(args, vault, password, vault_key=None, scopes=None):
    name = args.name.upper()
    if name not in vault:
        print(f"Error: '{name}' not found", file=sys.stderr)
        sys.exit(1)
    new_val = args.new_value
    if not new_val:
        try:
            new_val = getpass.getpass(f"New value for {name}: ")
        except (EOFError, KeyboardInterrupt):
            print("Aborted.", file=sys.stderr)
            sys.exit(1)
    try:
        warning = _commit_rotation(vault, password, vault_key, name, new_val)
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    log_event(f"cli: rotated {name}")
    print(f"Rotated {name}")
    if warning:
        print(warning, file=sys.stderr)
    _after_value_change(name, vault, password, vault_key, scopes)


def cmd_set_backup(args, vault, password, vault_key=None):
    name = args.name.upper()
    if name not in vault:
        print(f"Error: '{name}' not found", file=sys.stderr)
        sys.exit(EXIT_INTERRUPTED)
    try:
        backup_value = getpass.getpass(f"Backup value for {name}: ")
    except (EOFError, KeyboardInterrupt):
        print("Aborted.", file=sys.stderr)
        sys.exit(EXIT_INTERRUPTED)
    if not backup_value:
        print("Error: backup value cannot be empty", file=sys.stderr)
        sys.exit(1)

    info = vault[name]
    info["next_value"] = backup_value
    info["next_added"] = datetime.now().isoformat()
    info["dual_rotation"] = True
    _save_vault_for_session(vault, password, vault_key)
    log_event(f"cli: set backup for {name}")
    print(f"Backup staged for {name}")


def cmd_delete(args, vault, password, vault_key=None):
    name = args.name.upper()
    if name not in vault:
        print(f"Error: '{name}' not found", file=sys.stderr)
        sys.exit(1)
    if not args.yes:
        try:
            confirm = input(f"Delete '{name}'? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            print("Aborted.")
            return
        if confirm.strip().lower() != "y":
            print("Cancelled.")
            return
    del vault[name]
    warning = _save_and_publish(vault, password, vault_key=vault_key)
    log_event(f"cli: deleted {name}")
    print(f"Deleted {name}")
    if warning:
        print(warning, file=sys.stderr)


def cmd_status(args, vault, password, vault_key=None):
    counts = {"healthy": 0, "warning": 0, "critical": 0}
    for info in vault.values():
        counts[health_status(info)] += 1
    total = sum(counts.values())
    print(f"Vault: {total} key(s)")
    print(f"  ✓ healthy:   {counts['healthy']}")
    print(f"  ! warning:   {counts['warning']}")
    print(f"  ✗ critical:  {counts['critical']}")


def _connect_every_key(vault, project, password, vault_key):
    """Connect each key that has no connection to ``project`` yet, with defaults (nothing written).

    Skips internal ``_`` entries. A key whose connect needs a confirmation or fails on its
    own is skipped and returned as ``[(name, why)]``; a store-level failure propagates.
    """
    skipped = []
    for name in sorted(vault):
        entry = vault[name]
        if name.startswith("_") or not isinstance(entry, dict):
            continue
        if any(_same_path(conn["project"], project) for conn in _connections_of(entry)):
            continue
        try:
            _pc.connect(
                key_name=name, project=project, write=False, confirmed=(),
                actor=_core_actor(password), **_core_credentials(vault, password, vault_key),
            )
        except _pc.ConnectError as error:
            if error.code in _STORE_LEVEL_CODES:
                raise
            why = error.code
            if error.code == "confirmation_required":
                why = "needs " + ", ".join(error.detail.get("needs", []))
            skipped.append((name, why))
    return skipped


def _print_sync_results(results, config, project=None):
    """One ``Wrote N key(s) to FILE`` line per env file, then a line per connection not written."""
    by_file = {}
    for result in results:
        by_file.setdefault((result.project, result.file), []).append(result)
    for (folder, file), group in by_file.items():
        changed = sum(1 for r in group if r.written and r.change != "none")
        print(f"Wrote {changed} key(s) to {Path(folder) / file}")
    for result in results:
        if not result.written:
            print(f"Not written: {result.key} -> {_project_label(config, result.project)} {result.file} ({result.reason})")
        for warning in (result.health_warning, result.warning):
            if warning:
                print(warning, file=sys.stderr)
    return sum(1 for r in results if r.written and r.change != "none")


def cmd_inject(args, vault, password, vault_key=None):
    project = _abs_project(getattr(args, "project", None) or Path.cwd())
    skipped = []
    try:
        config = _connect_config()
        if not _project_is_registered(config, project):
            raise _pc.ConnectError("project_not_registered", {"project": project})
        if getattr(args, "all", False):
            skipped = _connect_every_key(vault, project, password, vault_key)
        results = _pc.sync(
            project=project, actor=_core_actor(password), **_core_credentials(vault, password, vault_key),
        )
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    for name, why in skipped:
        print(f"Skipped {name} ({why}); connect it with: pushkey connect {name} --project PATH")
    if not results:
        print(f"No keys are connected to {project}. Use `pushkey connect NAME --project PATH`, or `inject --all`.")
        return
    changed = _print_sync_results(results, config)
    log_event(f"cli: injected {changed} key(s) into {_project_label(config, project)}")
    if any(not r.written for r in results):
        sys.exit(EXIT_IO)


def cmd_connect(args, vault, password, vault_key=None):
    _connect_flow(args, vault, password, vault_key, args.name.upper())


def cmd_where(args, vault, password, vault_key=None):
    name = args.name.upper()
    try:
        config = load_config(strict=True)
    except ConfigUnreadableError as error:
        _connect_error_exit(error)
    if not isinstance(vault.get(name), dict):
        _connect_error_exit(_pc.ConnectError("key_not_found", {"key": name}))
    rows = _pc.status(vault, config, key_name=name)
    if not rows:
        print(f"{name} is not connected to any project.")
        return
    for row in rows:
        line = f"{row.project_name}  {row.file}  {row.var}  {row.state}"
        if row.state == "not_written" and row.reason:
            line += f"  ({row.reason})"
        print(line)


def cmd_sync(args, vault, password, vault_key=None):
    name = args.name.upper() if getattr(args, "name", None) else None
    project = _abs_project(args.project) if getattr(args, "project", None) else None
    try:
        config = _connect_config()
        results = _pc.sync(
            key_name=name, project=project, actor=_core_actor(password),
            **_core_credentials(vault, password, vault_key),
        )
    except _CORE_ERRORS as error:
        _connect_error_exit(error)
    if not results:
        print("Nothing to sync: no connections matched.")
        return
    for result in results:
        if not result.written:
            outcome = f"not written ({result.reason})"
        else:
            outcome = "updated" if result.change != "none" else "up to date"
        print(f"{result.key} -> {_project_label(config, result.project)} {result.file} as {result.var}: {outcome}")
        for warning in (result.health_warning, result.warning):
            if warning:
                print(warning, file=sys.stderr)
    if any(not r.written for r in results):
        sys.exit(EXIT_IO)


def cmd_project(args, vault, password, vault_key=None):
    action = args.project_command
    try:
        if action == "add":
            canonical, record = _pc.register_project(_abs_project(args.path), name=getattr(args, "name", None))
            log_event(f"cli: registered project {record.get('name')}")
            print(f"Registered project {record.get('name')} ({canonical})")
        elif action == "remove":
            saved = _pc.unregister_project(_abs_project(args.path), **_core_credentials(vault, password, vault_key))
            log_event(f"cli: removed project {Path(_abs_project(args.path)).name}")
            print(f"Removed project {_abs_project(args.path)}; {len(saved.value)} key(s) disconnected")
        elif action == "list":
            _repl_projects(vault)
        elif action == "dismiss-notice":
            _pcm.dismiss_notice()
            print("Notice dismissed.")
    except _CORE_ERRORS as error:
        _connect_error_exit(error)


def cmd_import(args, vault, password, vault_key=None):
    path = Path(args.file)
    if not path.exists():
        print(f"Error: '{path}' not found", file=sys.stderr)
        sys.exit(EXIT_IO)
    content = path.read_text(encoding="utf-8")
    now = datetime.now().isoformat()
    added = skipped = 0
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _ENV_LINE.match(line)
        if not m:
            continue
        name = m.group(1).upper()
        value = m.group(2).strip().strip('"').strip("'")
        if name in vault:
            skipped += 1
            continue
        provider = detect_provider(name, value)
        vault[name] = {
            "value": value,
            "created": now,
            "rotated": None,
            "provider": provider,
            "env": "all",
            "projects": [],
            "notes": f"imported from {path.name}",
            "rotation_count": 0,
        }
        added += 1

    if added:
        _save_and_publish(vault, password, vault_key=vault_key)
        log_event(f"cli: imported {added} keys from {path.name}")
    print(f"Imported {added} key(s), skipped {skipped} existing")


def _menu_registry():
    return _wm.WinRegistry()


def cmd_menu(args):
    """`pushkey menu install | remove | status`: the Explorer entry; never unlocks the vault."""
    if not _wm.supported():
        print("The Explorer menu is Windows only.", file=sys.stderr)
        sys.exit(EXIT_USAGE)
    registry = _menu_registry()
    if args.menu_command == "install":
        executable, script, icon = _wm.default_target()
        try:
            written = _wm.install(registry, executable=executable, script=script, icon=icon, force=args.force)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(EXIT_USAGE)
        except OSError as exc:
            print(f"Error: could not write the Explorer menu entry: {exc}", file=sys.stderr)
            try:
                _wm.remove(registry)
            except OSError as undo_exc:
                print(f"Error: could not remove the half-written entry: {undo_exc}", file=sys.stderr)
            print("The Explorer menu entry is not installed now; run `pushkey menu install` again.", file=sys.stderr)
            sys.exit(EXIT_ERROR)
        for which, key in _wm.MENU_KEYS.items():
            command = _wm.menu_command(_wm.PLACEHOLDERS[which], executable=executable, script=script)
            print(f"Installed HKCU\\{key}")
            print(f"  runs: {command}")
        if getattr(sys, "frozen", False):
            print("Warning: Smart App Control may block an unsigned Pushkey exe from starting.")
        return
    if args.menu_command == "remove":
        removed = _wm.remove(registry)
        if not removed:
            print("The Explorer menu entry is not installed.")
        for key in removed:
            print(f"Removed HKCU\\{key}")
        return
    for key, command in _wm.status(registry).items():
        if command is None:
            print(f"HKCU\\{key}: not installed")
        else:
            print(f"HKCU\\{key}: {command}")


def cmd_completion(args):
    commands = " ".join(CLI_COMMANDS)
    if args.shell == "bash":
        print(
            "_pushkey_complete() {\n"
            "  local cur=\"${COMP_WORDS[COMP_CWORD]}\"\n"
            f"  COMPREPLY=( $(compgen -W \"{commands}\" -- \"$cur\") )\n"
            "}\n"
            "complete -F _pushkey_complete pushkey"
        )
        return
    if args.shell == "powershell":
        quoted = ", ".join(f"'{command}'" for command in CLI_COMMANDS)
        print(
            "Register-ArgumentCompleter -Native -CommandName pushkey -ScriptBlock {\n"
            "  param($wordToComplete)\n"
            f"  $commands = @({quoted})\n"
            "  $commands | Where-Object { $_ -like \"$wordToComplete*\" } | ForEach-Object {\n"
            "    [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)\n"
            "  }\n"
            "}"
        )
        return
    print(f"Error: unsupported shell '{args.shell}'", file=sys.stderr)
    sys.exit(EXIT_USAGE)


# ── entry point ───────────────────────────────────────────────────────────────

def _add_connect_options(parser):
    """The options ``add --project`` and ``connect`` share."""
    parser.add_argument("--project", help="Project folder to connect the key to (register it first with: project add)")
    parser.add_argument("--file", help="Env file in the project (default: the project's default file)")
    parser.add_argument("--as", dest="as_var", metavar="VAR", help="Variable name in the file (default: the key name)")
    parser.add_argument("--yes", "-y", action="store_true", help="Answer the plain Confirm? question")
    parser.add_argument(
        "--confirm", action="append", choices=["env_mismatch", "public_prefix"],
        help="Accept an extra warning without a terminal (repeatable); --yes never covers these",
    )


class _StrictParser(argparse.ArgumentParser):
    """An ArgumentParser that does not accept abbreviated options (``--al`` for ``--all``).

    The scope gates and the shell read the words as typed, so a prefix spelling must not parse.
    Sub-parsers are built from the parent's class and inherit this.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)


def _build_parser():
    parser = _StrictParser(
        prog="pushkey",
        description="Pushkey - encrypted API key manager",
    )
    parser.add_argument("--password", "-p", help="Master password (or set PUSHKEY_MASTER)")
    parser.add_argument(
        "--token",
        help="Scoped agent token, pk_agent_... (or set PUSHKEY_AGENT_TOKEN). "
             "Grants only the read/write/inject scopes the token was created with.",
    )
    sub = parser.add_subparsers(dest="command", required=False)

    p_add = sub.add_parser(
        "add", help="Add a new key (optionally connect it to a project)",
        epilog="Omit VALUE to be prompted (hidden).",
    )
    p_add.add_argument("name", nargs="?", default=None, help="Key name, e.g. OPENAI_API_KEY (optional with --here)")
    p_add.add_argument("value", nargs="?", default=None, help="Key value (omit to be prompted, hidden)")
    p_add.add_argument("--notes", help="Optional notes")
    p_add.add_argument("--here", action="store_true", help="Add a key for a folder (from a folder window)")
    p_add.add_argument("--folder", metavar="PATH", help="The folder for --here (default: the current directory)")
    p_add.add_argument("--popup", action="store_true", help="Window behaviour for the Explorer menu (with --here)")
    p_add.add_argument("--idle-timeout", type=int, default=None, metavar="SECONDS", help="Seconds per prompt (with --here)")
    _add_connect_options(p_add)

    p_connect = sub.add_parser("connect", help="Connect an existing key to a variable in a project's env file")
    p_connect.add_argument("name", help="Key name")
    _add_connect_options(p_connect)

    p_where = sub.add_parser("where", help="Show where a key is connected and whether each file is up to date")
    p_where.add_argument("name")

    p_sync = sub.add_parser("sync", help="Rewrite connected env files with current key values")
    p_sync.add_argument("name", nargs="?", default=None, help="Only this key")
    p_sync.add_argument("--project", help="Only this project folder")

    p_project = sub.add_parser("project", help="Register or remove project folders (master password only)")
    project_sub = p_project.add_subparsers(dest="project_command", required=True)
    p_project_add = project_sub.add_parser("add", help="Register a project folder")
    p_project_add.add_argument("path")
    p_project_add.add_argument("--name", help="Display name (default: the folder name)")
    p_project_remove = project_sub.add_parser("remove", help="Unregister a project and disconnect its keys")
    p_project_remove.add_argument("path")
    project_sub.add_parser("list", help="List registered projects")
    project_sub.add_parser("dismiss-notice", help="Dismiss the one-time migration notice")

    p_get = sub.add_parser("get", help="Print a key value")
    p_get.add_argument("name")
    p_get.add_argument("--clip", "-c", action="store_true", help="Copy to clipboard")

    p_list = sub.add_parser("list", help="List all keys")
    p_list.add_argument("--status", choices=["healthy", "warning", "critical"], help="Filter by health status")
    p_list.add_argument("--json", action="store_true", help="JSON output")

    p_rotate = sub.add_parser("rotate", help="Rotate key to a new value")
    p_rotate.add_argument("name")
    p_rotate.add_argument("new_value", nargs="?", default=None, help="New value (prompted if omitted)")

    p_set_backup = sub.add_parser("set-backup", help="Stage a backup key value")
    p_set_backup.add_argument("name")

    p_delete = sub.add_parser("delete", help="Delete a key")
    p_delete.add_argument("name")
    p_delete.add_argument("--yes", "-y", action="store_true", help="Skip confirmation")

    sub.add_parser("status", help="Health summary")

    p_inject = sub.add_parser("inject", help="Write the keys connected to a project into its env files")
    p_inject.add_argument("--project", help="Project path (default: current directory)")
    p_inject.add_argument(
        "--all", action="store_true", dest="all",
        help="Connect every key to the project with defaults first (master password only)",
    )

    p_import = sub.add_parser("import", help="Bulk import keys from a .env file")
    p_import.add_argument("file", help="Path to .env file")

    p_init = sub.add_parser("init", help="Initialize a new vault")
    p_init.add_argument(
        "--recovery-file",
        help="Required for non-interactive init; recovery code is written atomically",
    )
    sub.add_parser("app", help="Launch web UI in browser")
    p_completion = sub.add_parser("completion", help="Print shell completion script")
    p_completion.add_argument("shell", choices=["bash", "powershell"])
    p_menu = sub.add_parser("menu", help="Windows Explorer right-click entry \"Add key with Pushkey\"")
    menu_sub = p_menu.add_subparsers(dest="menu_command", required=True)
    p_menu_install = menu_sub.add_parser("install", help="Add the entry for this user (no admin rights)")
    p_menu_install.add_argument("--force", action="store_true", help="Install even from a .worktrees checkout")
    menu_sub.add_parser("remove", help="Remove the entry")
    menu_sub.add_parser("status", help="Show whether the entry is installed")
    parser.add_command_parser = p_add  # _check_add_usage reports through the add subcommand
    return parser


def _run_command(args, vault, password, vault_key, scopes):
    """Run one parsed vault command (the scope gate has already passed)."""
    handlers = {
        "add": cmd_add,
        "get": cmd_get,
        "list": cmd_list,
        "rotate": cmd_rotate,
        "set-backup": cmd_set_backup,
        "delete": cmd_delete,
        "status": cmd_status,
        "inject": cmd_inject,
        "import": cmd_import,
        "connect": cmd_connect,
        "where": cmd_where,
        "sync": cmd_sync,
        "project": cmd_project,
    }
    handler = handlers[args.command]
    if args.command in ("rotate", "add"):
        return handler(args, vault, password, vault_key, scopes=scopes)
    return handler(args, vault, password, vault_key)


def _check_add_usage(parser, args):
    """The ``add`` option rules argparse cannot state; exits 2 through ``parser.error``."""
    if args.command != "add":
        return
    parser = getattr(parser, "add_command_parser", parser)  # errors read "pushkey add: error: ..." as before
    if args.here:
        if args.project:
            parser.error("--here cannot be combined with --project")
        if args.value is not None:
            parser.error("--here never takes a value on the command line")
        if args.idle_timeout is not None:
            if not args.popup:
                parser.error("--idle-timeout needs --popup")
            if args.idle_timeout <= 0:
                parser.error("--idle-timeout must be more than 0")
        return
    if args.name is None:
        parser.error("the following arguments are required: name")
    for option, given in (
        ("--folder", args.folder is not None),
        ("--popup", args.popup),
        ("--idle-timeout", args.idle_timeout is not None),
    ):
        if given:
            parser.error(f"{option} needs --here")


_POPUP_IDLE_SECONDS = 120
_POPUP_CLOSE_SECONDS = 5
_POPUP_PRESS_KEY = "Press any key to close."


def _popup_seconds(n):
    """A seconds count as the popup prints it: 120, 5, 2.5 (no trailing ``.0``)."""
    return str(int(n)) if float(n).is_integer() else str(n)


def _run_popup(args, body):
    """Run ``body`` the way the Explorer window needs it: idle limit, closing countdown, pause on trouble.

    ``body`` does the whole ``add --here`` run and returns True only when the value was saved
    to the env file with nothing left undone (the window counts down), ``_SAVED_WITH_WARNINGS``
    when it was saved but something was not (exit 0, the window pauses). Exits with the run's
    code; without a console it just returns ``body()``.
    """
    global _PROMPTS
    if not _td.available():
        print("--popup needs a Windows console; running without timers.")
        return body()
    previous = _PROMPTS
    _PROMPTS = _TimedPrompts(args.idle_timeout or _POPUP_IDLE_SECONDS)
    saved = False
    code = EXIT_ERROR
    pause = True
    try:
        outcome = body()
        saved = outcome is True
        code = EXIT_OK if saved or outcome is _SAVED_WITH_WARNINGS else EXIT_ERROR
    except _td.InputTimeout as stop:
        print()
        print(f"No input for {_popup_seconds(stop.seconds)} s. Nothing was saved. Closing.")
        pause = False
    except (_td.InputCancelled, KeyboardInterrupt):
        print()
        print("Cancelled.")
    except SystemExit as stop:
        if isinstance(stop.code, int):
            code = stop.code or EXIT_ERROR
        else:
            if stop.code is not None:
                print(stop.code, file=sys.stderr)
            code = EXIT_ERROR
    except Exception as error:
        detail = f"Error: {type(error).__name__}"
        if isinstance(error, OSError):
            if error.strerror:
                detail += f": {error.strerror}"
            if error.filename:
                detail += f" ({error.filename})"
        print(detail, file=sys.stderr)
    finally:
        _PROMPTS = previous
    try:
        if saved:
            _td.flush_keys()
            print(f"Closing in {_POPUP_CLOSE_SECONDS} s. Press any key to keep it open.")
            if _td.wait_any_key(_POPUP_CLOSE_SECONDS):
                _td.flush_keys()
                print(_POPUP_PRESS_KEY)
                _td.wait_any_key(None)
        elif pause:
            _td.flush_keys()
            print(_POPUP_PRESS_KEY)
            _td.wait_any_key(None)
    except KeyboardInterrupt:
        pass
    sys.exit(code)


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "--local-api-server":
        from pushkey_local_api import run_server
        return run_server()
    parser = _build_parser()
    args = parser.parse_args()

    if args.command is None:
        return _pre_unlock_shell(args)

    if args.command == "init":
        init_password = os.environ.get("PUSHKEY_MASTER") or args.password
        return _cmd_init(args.recovery_file, password=init_password)

    if args.command == "app":
        return _cmd_app(blocking=True)

    if args.command == "completion":
        return cmd_completion(args)

    if args.command == "menu":
        return cmd_menu(args)

    if args.command == "add":
        _check_add_usage(parser, args)
        if args.here and args.popup:
            def body():
                args.here_plan = _here_resolve(args)
                vault, password, vault_key, scopes = _open_vault(args, tries=3)
                _require_command_scope(args.command, scopes, args)
                return _run_command(args, vault, password, vault_key, scopes)

            _run_popup(args, body)
            return
        if args.here:
            args.here_plan = _here_resolve(args)

    vault, password, vault_key, scopes = _open_vault(args)
    _require_command_scope(args.command, scopes, args)
    _run_command(args, vault, password, vault_key, scopes)


# ── init ──────────────────────────────────────────────────────────────────────

def _stdin_is_interactive():
    return bool(getattr(sys.stdin, "isatty", lambda: False)())


def _write_recovery_file(path, recovery_code):
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(str(destination), flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as handle:
            handle.write(recovery_code + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(destination, 0o600)
        except OSError:
            pass
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def _cmd_init(recovery_file=None, password=None):
    _s.ensure_vault_dir()
    if _s.VAULT_FILE.exists():
        print(f"{C_RED}Vault already exists at {_s.VAULT_FILE}{C_RESET}", file=sys.stderr)
        sys.exit(1)
    if password is not None:
        pw1 = password
    else:
        try:
            pw1 = getpass.getpass("Choose master password (>=8 chars): ")
            pw2 = getpass.getpass("Confirm password: ")
        except (EOFError, KeyboardInterrupt):
            print("Aborted.", file=sys.stderr)
            sys.exit(1)
        if pw1 != pw2:
            print(f"{C_RED}Passwords do not match.{C_RESET}", file=sys.stderr)
            sys.exit(1)
    if len(pw1) < 8:
        print(f"{C_RED}Password too short.{C_RESET}", file=sys.stderr)
        sys.exit(1)
    recovery_code = generate_recovery_code()
    recovery_destination = None
    if _stdin_is_interactive() and not recovery_file:
        print(
            "\nRecovery code (store this offline; it is the only way to reset "
            "a forgotten password):"
        )
        print(recovery_code)
        try:
            confirmation = input("Type I SAVED IT to create the vault: ").strip()
        except (EOFError, KeyboardInterrupt):
            confirmation = ""
        if confirmation != "I SAVED IT":
            print("Aborted: recovery code was not confirmed.", file=sys.stderr)
            sys.exit(1)
    else:
        if not recovery_file:
            print(
                "Non-interactive initialization requires --recovery-file; "
                "the recovery code will not be printed.",
                file=sys.stderr,
            )
            sys.exit(2)
        recovery_destination = _write_recovery_file(recovery_file, recovery_code)
        print(f"Recovery code written to {recovery_destination}")
    try:
        _save_and_publish({}, pw1, recovery_code=recovery_code)
    except Exception:
        if recovery_destination is not None:
            recovery_destination.unlink(missing_ok=True)
            try:
                parent_fd = os.open(
                    str(recovery_destination.parent),
                    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
                )
                try:
                    os.fsync(parent_fd)
                finally:
                    os.close(parent_fd)
            except OSError:
                pass
        raise
    log_event("cli: vault initialized")
    print(f"{C_GREEN}Vault created at {_s.VAULT_FILE}{C_RESET}")


# ── app launcher ──────────────────────────────────────────────────────────────

def _port_in_use(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def _cmd_app(blocking=False):
    frozen = bool(getattr(sys, "frozen", False))
    api_path = Path(__file__).parent / "pushkey_local_api.py"
    if not frozen and not api_path.exists():
        print(f"{C_RED}pushkey_local_api.py not found alongside CLI{C_RESET}", file=sys.stderr)
        if blocking:
            sys.exit(1)
        return None

    port = None
    for p in range(7654, 7660):
        if not _port_in_use(p):
            port = p
            break
    if port is None:
        print(f"{C_RED}No free port in 7654-7659{C_RESET}", file=sys.stderr)
        if blocking:
            sys.exit(1)
        return None

    token = secrets.token_urlsafe(24)
    env = {
        **os.environ,
        "PUSHKEY_LOCAL_PORT": str(port),
        "PUSHKEY_LAUNCH_TOKEN": token,
    }
    command = (
        [sys.executable, "--local-api-server"]
        if frozen
        else [sys.executable, str(api_path)]
    )
    proc = subprocess.Popen(command, env=env)

    ready = False
    for _ in range(20):
        try:
            _s.urlopen_checked(f"http://127.0.0.1:{port}/healthz", timeout=0.5)
            ready = True
            break
        except Exception:
            time.sleep(0.5)

    if not ready:
        print(f"{C_RED}API failed to start{C_RESET}", file=sys.stderr)
        try:
            proc.kill()
        except Exception:
            pass
        if blocking:
            sys.exit(1)
        return None

    # URL fragments are never sent in HTTP requests or access logs. The web app
    # exchanges this one-time bootstrap credential for an in-memory session.
    url = f"http://127.0.0.1:{port}/#t={token}"
    try:
        webbrowser.open(url)
    except Exception:
        pass
    print(f"  {C_GREEN}✓ Opened secure web app in your browser.{C_RESET}")
    print(f"  {C_DIM}If nothing opened, rerun 'pushkey app' instead of opening the local URL manually.{C_RESET}")

    if blocking:
        try:
            proc.wait()
        except KeyboardInterrupt:
            try:
                proc.terminate()
            except Exception:
                pass
        return None
    return proc


# ── REPL ──────────────────────────────────────────────────────────────────────

_REPL_COMMANDS = ["list", "get", "copy", "add", "rotate", "delete",
                  "connect", "where", "sync", "inject", "project", "projects", "security", "app", "desktop",
                  "status", "help", "about", "agents", "exit", "quit"]


def _setup_readline(vault, history_file):
    try:
        import readline as _rl
    except Exception:
        try:
            import pyreadline3 as _rl  # type: ignore
        except Exception:
            return None
    try:
        history_file.parent.mkdir(parents=True, exist_ok=True)
        if history_file.exists():
            try:
                _rl.read_history_file(str(history_file))
            except Exception:
                pass
        _rl.set_history_length(500)
    except Exception:
        pass

    def _completer(text, state):
        try:
            line = _rl.get_line_buffer()
            tokens = line.split()
            if len(tokens) <= 1 and not line.endswith(" "):
                opts = [c for c in _REPL_COMMANDS if c.startswith(text)]
            else:
                cmd = tokens[0] if tokens else ""
                if cmd in ("get", "copy", "rotate", "delete"):
                    opts = [n for n in vault.keys() if n.startswith(text.upper())]
                else:
                    opts = []
            return opts[state] if state < len(opts) else None
        except Exception:
            return None

    try:
        _rl.set_completer(_completer)
        _rl.parse_and_bind("tab: complete")
    except Exception:
        pass
    return _rl


def _forget_line(rl, line):
    """Drop the line just read from readline's in-memory history (best effort; the file is filtered on save too)."""
    if rl is None:
        return
    try:
        length = rl.get_current_history_length()
        if length and rl.get_history_item(length).strip() == line.strip():
            rl.remove_history_item(length - 1)
    except Exception:
        pass


def _scrub_history_file(history_file):
    """Remove every line that carries a typed secret value from the history file."""
    try:
        with open(history_file, "r", encoding="utf-8", errors="surrogateescape", newline="") as handle:
            lines = handle.read().splitlines(keepends=True)
        kept = [line for line in lines if not _line_carries_value(line)]
        if len(kept) != len(lines):
            with open(history_file, "w", encoding="utf-8", errors="surrogateescape", newline="") as handle:
                handle.write("".join(kept))
    except Exception:
        pass


def _save_history(rl, history_file):
    if rl is None:
        return
    try:
        rl.write_history_file(str(history_file))
    except Exception:
        return
    _scrub_history_file(history_file)


def _project_summary(vault):
    config = load_config()
    projects = []
    registered = config.get("projects", {}) if isinstance(config, dict) else {}
    for path, meta in sorted(registered.items()):
        assigned = [name for name, entry in sorted(vault.items()) if path in (entry.get("projects") or [])]
        projects.append({
            "path": path,
            "name": meta.get("name", Path(path).name) if isinstance(meta, dict) else Path(path).name,
            "keys": assigned,
        })
    for name, entry in sorted(vault.items()):
        for path in entry.get("projects") or []:
            if not any(project["path"] == path for project in projects):
                projects.append({"path": path, "name": Path(path).name, "keys": [name]})
            else:
                for project in projects:
                    if project["path"] == path and name not in project["keys"]:
                        project["keys"].append(name)
    return projects


def _agent_token_count() -> int:
    try:
        import pushkey_agent_tokens as _at
        return len(_at.list_tokens())
    except Exception:
        return 0


def _render_brand_header() -> None:
    _print_pushkey_ascii_art()
    print(f"{C_DIM}Local encrypted API key vault for developers, apps, and autonomous agents.{C_RESET}")
    print()


def _color_for_age(age):
    if age == float("inf"):
        return C_DIM
    if age < 60:
        return C_GREEN
    if age <= 90:
        return C_ORANGE
    return C_RED


def _minimap(age):
    if age == float("inf"):
        return "░" * 10
    blocks = int(min(10, max(0, age / 90.0 * 10)))
    return "█" * blocks + "░" * (10 - blocks)


def _render_dashboard(vault):
    counts = {"healthy": 0, "warning": 0, "critical": 0}
    backup_staged = 0
    for info in vault.values():
        counts[health_status(info)] += 1
        if info.get("next_value"):
            backup_staged += 1
    total = sum(counts.values())
    need_rot = counts["warning"] + counts["critical"]
    projects = _project_summary(vault)
    token_count = _agent_token_count()

    _render_brand_header()
    line1 = f"  {total} keys total   {need_rot} need rotation   {backup_staged} backup staged  "
    line2 = f"  {len(projects)} Projects   {token_count} Agent tokens   {counts['critical']} critical  "
    width = max(len(line1), len(line2)) + 2
    top = "╔" + "═" * (width - 2) + "╗"
    mid = "╚" + "═" * (width - 2) + "╝"
    print(f"{C_CYAN}{top}{C_RESET}")
    print(f"{C_CYAN}║{C_RESET}{C_WHITE}{line1.ljust(width - 2)}{C_RESET}{C_CYAN}║{C_RESET}")
    print(f"{C_CYAN}║{C_RESET}{line2.ljust(width - 2)}{C_CYAN}║{C_RESET}")
    print(f"{C_CYAN}{mid}{C_RESET}")
    print(f"  {C_GREEN}✓ healthy ({counts['healthy']}){C_RESET}   "
          f"{C_ORANGE}⚠ warning ({counts['warning']}){C_RESET}   "
          f"{C_RED}✗ critical ({counts['critical']}){C_RESET}")
    print()
    print(f"{C_WHITE}Quick actions{C_RESET}")
    actions = [
        "[1] Add key", "[2] Get key", "[3] Inject project", "[4] Rotate key",
        "[5] Projects", "[6] Agents", "[7] Security", "[8] Launch app",
    ]
    print("  " + "   ".join(f"{C_CYAN}{item}{C_RESET}" for item in actions[:4]))
    print("  " + "   ".join(f"{C_CYAN}{item}{C_RESET}" for item in actions[4:]))
    print()
    print(f"{C_WHITE}Projects{C_RESET}")
    if projects:
        for project in projects[:3]:
            keys = ", ".join(project["keys"][:3]) if project["keys"] else "no assigned keys"
            display_name = project.get("name") or Path(project["path"]).name or project["path"]
            print(f"  {C_CYAN}{display_name}{C_RESET}  {C_DIM}{project['path']}{C_RESET}  {len(project['keys'])} key(s): {keys}")
    else:
        print(f"  {C_DIM}No linked projects yet. Use: project add <path>{C_RESET}")
    print()
    print(f"{C_WHITE}Agent tokens{C_RESET}")
    print(f"  {token_count} token(s). Use {C_CYAN}agents list{C_RESET}, {C_CYAN}agents create <name> read,write,inject{C_RESET}, {C_CYAN}agents revoke <token_id>{C_RESET}")


def _render_stale_warnings(vault, password, vault_key=None, scopes=None):
    stale = []
    for name, info in vault.items():
        age = days_since(info.get("rotated") or info.get("created"))
        if age != float("inf") and age > 90:
            stale.append((name, int(age)))
    if not stale:
        return
    stale.sort(key=lambda x: -x[1])
    print()
    print(f"{C_ORANGE}⚠  {len(stale)} key(s) need rotation:{C_RESET}")
    w = max(len(n) for n, _ in stale)
    for name, age in stale:
        print(f"   {C_CYAN}{name.ljust(w)}{C_RESET}  {C_RED}{age}d{C_RESET}")
    if scopes is not None and "write" not in scopes:
        return  # this session may not rotate: list only
    try:
        choice = input("   Press Enter to skip, or type a name to rotate: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if not choice:
        return
    target = choice.upper()
    if target in vault:
        _repl_rotate(vault, password, target, vault_key, scopes)
    else:
        print(f"   {C_DIM}Unknown key. Continuing.{C_RESET}")


def _repl_list(vault, status_filter=None):
    rows = []
    for name, info in sorted(vault.items()):
        st = health_status(info)
        if status_filter and st != status_filter:
            continue
        age = days_since(info.get("rotated") or info.get("created"))
        rows.append((name, info, st, age))
    if not rows:
        print("  No keys.")
        return
    w_name = max(len(r[0]) for r in rows)
    w_prov = max(len(r[1].get("provider") or "—") for r in rows)
    w_env = max(len(r[1].get("env") or "all") for r in rows)
    icon = {"healthy": f"{C_GREEN}✓{C_RESET}",
            "warning": f"{C_ORANGE}⚠{C_RESET}",
            "critical": f"{C_RED}✗{C_RESET}"}
    for name, info, st, age in rows:
        prov = info.get("provider") or "—"
        envv = info.get("env") or "all"
        age_str = f"{int(age)}d" if age != float("inf") else "?"
        bar = _minimap(age)
        col = _color_for_age(age)
        print(f"  {C_CYAN}{name.ljust(w_name)}{C_RESET}  "
              f"{C_DIM}{prov.ljust(w_prov)}{C_RESET}  "
              f"{envv.ljust(w_env)}  "
              f"{col}{bar}{C_RESET}  {age_str:>4}  {icon.get(st, '?')}")


def _copy_to_clipboard(text):
    try:
        import pyperclip  # type: ignore
        pyperclip.copy(text)
        return True
    except Exception:
        pass
    if sys.platform.startswith("win"):
        try:
            # No shell=True: the command is a fixed list, so the shell added
            # nothing but an injection surface if this ever became dynamic.
            p = subprocess.Popen(["clip"], stdin=subprocess.PIPE)
            p.communicate(input=text.encode("utf-16le"))
            return True
        except Exception:
            return False
    if sys.platform == "darwin":
        try:
            p = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
            p.communicate(input=text.encode("utf-8"))
            return True
        except Exception:
            return False
    for tool, args in (("xclip", ["xclip", "-selection", "clipboard"]),
                       ("xsel", ["xsel", "--clipboard", "--input"])):
        if shutil.which(tool):
            try:
                p = subprocess.Popen(args, stdin=subprocess.PIPE)
                p.communicate(input=text.encode("utf-8"))
                return True
            except Exception:
                continue
    return False


def _repl_copy(vault, name):
    if name not in vault:
        print(f"{C_RED}Unknown key. Try: list{C_RESET}")
        return
    if not _copy_to_clipboard(vault[name]["value"]):
        print(f"{C_RED}Clipboard unavailable. Install pyperclip.{C_RESET}")
        return
    print(f"  {C_GREEN}✓{C_RESET} {C_CYAN}{name}{C_RESET} copied. {C_DIM}Clears in 30s.{C_RESET}")
    threading.Timer(30, lambda: _copy_to_clipboard("")).start()


def _repl_add(vault, password, vault_key=None):
    try:
        name = input("  Key name: ").strip().upper()
        if not name:
            print("  Aborted.")
            return
        if name in vault:
            print(f"{C_RED}'{name}' already exists. Use rotate.{C_RESET}")
            return
        value = getpass.getpass("  Value (hidden): ")
        if not value.strip():
            print("  Aborted.")
            return
        notes = input("  Notes (optional): ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n  Aborted.")
        return
    provider = detect_provider(name, value)
    now = datetime.now().isoformat()
    vault[name] = {
        "value": value, "created": now, "rotated": None,
        "provider": provider, "env": "all", "projects": [],
        "notes": notes, "rotation_count": 0,
    }
    _save_and_publish(vault, password, vault_key=vault_key)
    log_event(f"cli: added {name}")
    print(f"  {C_GREEN}✓ Added {name}{C_RESET}")


def _repl_rotate(vault, password, name, vault_key=None, scopes=None):
    if name not in vault:
        print(f"{C_RED}Unknown key. Try: list{C_RESET}")
        return
    try:
        new_val = getpass.getpass(f"  New value for {name} (hidden): ")
    except (EOFError, KeyboardInterrupt):
        print("\n  Aborted.")
        return
    if not new_val.strip():
        print("  Aborted.")
        return
    info = vault[name]
    old_age = days_since(info.get("rotated") or info.get("created"))
    try:
        warning = _commit_rotation(vault, password, vault_key, name, new_val.strip())
    except _CORE_ERRORS as error:
        print(f"{C_RED}{_describe_core_error(error)[0]}{C_RESET}")
        return
    log_event(f"cli: rotated {name}")
    age_str = f"{int(old_age)}d" if old_age != float("inf") else "?"
    print(f"  {C_GREEN}✓ Rotated. Was {age_str} old.{C_RESET}")
    if warning:
        print(warning, file=sys.stderr)
    _after_value_change(name, vault, password, vault_key, scopes, indent="  ")


def _repl_delete(vault, password, name, vault_key=None):
    if name not in vault:
        print(f"{C_RED}Unknown key. Try: list{C_RESET}")
        return
    try:
        confirm = input(f"  Delete {C_CYAN}{name}{C_RESET}? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if confirm != "y":
        print("  Cancelled.")
        return
    del vault[name]
    _save_and_publish(vault, password, vault_key=vault_key)
    log_event(f"cli: deleted {name}")
    print(f"  {C_GREEN}✓ Deleted {name}{C_RESET}")


def _repl_get(vault, name):
    if name not in vault:
        print(f"{C_RED}Unknown key. Try: list{C_RESET}")
        return
    print(vault[name]["value"])


def _repl_inject(vault, password, project_arg=None, vault_key=None):
    project = _abs_project(project_arg or Path.cwd())
    connected = sorted(
        name for name, entry in vault.items()
        if not name.startswith("_") and any(_same_path(c["project"], project) for c in _connections_of(entry))
    )
    if not connected:
        print(f"  {C_DIM}No keys are connected to {project}. Use: connect NAME --project PATH{C_RESET}")
        return
    print(f"  {C_DIM}Inject writes the keys connected to this project into its env files.{C_RESET}")
    print(f"  Project: {C_CYAN}{project}{C_RESET}")
    print(f"  Will write: {', '.join(connected)}")
    try:
        confirm = input("  Confirm? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if confirm != "y":
        print("  Cancelled.")
        return
    cmd_inject(argparse.Namespace(project=project, all=False), vault, password, vault_key)


def _repl_project_add(project_arg: str, name=None):
    """Register a project folder; returns its registered path, or None when it could not be."""
    try:
        canonical, record = _pc.register_project(_abs_project(project_arg), name=name)
    except _pc.ConnectError as error:
        if error.code == "project_exists":
            print(f"  {C_DIM}Already linked:{C_RESET} {C_CYAN}{error.detail.get('project', project_arg)}{C_RESET}")
            return error.detail.get("project")
        print(f"{C_RED}{_describe_core_error(error)[0]}{C_RESET}")
        return None
    except _CORE_ERRORS as error:
        print(f"{C_RED}{_describe_core_error(error)[0]}{C_RESET}")
        return None
    log_event(f"cli: registered project {record.get('name')}")
    print(f"  {C_GREEN}✓ Linked project{C_RESET} {C_CYAN}{canonical}{C_RESET}")
    return canonical


def _repl_project_remove(vault, password, project_arg: str, vault_key=None) -> None:
    try:
        path = _abs_project(project_arg)
        saved = _pc.unregister_project(path, **_core_credentials(vault, password, vault_key))
    except _CORE_ERRORS as error:
        print(f"{C_RED}{_describe_core_error(error)[0]}{C_RESET}")
        return
    log_event(f"cli: removed project {Path(path).name}")
    print(f"  {C_GREEN}✓ Removed project{C_RESET} {C_CYAN}{path}{C_RESET} ({len(saved.value)} key(s) disconnected)")


def _repl_project_assign(vault, password, project_arg: str, key_names: list[str], vault_key=None) -> None:
    """Connect keys to a registered project without writing a file (write it later with inject)."""
    missing = [name.upper() for name in key_names if name.upper() not in vault]
    if missing:
        print(f"{C_RED}Unknown keys: {', '.join(missing)}{C_RESET}")
        return
    project = _abs_project(project_arg)
    assigned = []
    for raw_name in key_names:
        name = raw_name.upper()
        try:
            _pc.connect(
                key_name=name, project=project, write=False, confirmed=(),
                actor=_core_actor(password), **_core_credentials(vault, password, vault_key),
            )
        except _pc.ConnectError as error:
            if error.code == "confirmation_required":
                needs = ", ".join(error.detail.get("needs", []))
                print(f"{C_ORANGE}Skipped {name}: needs confirmation ({needs}). Use: connect {name} --project PATH{C_RESET}")
                continue
            print(f"{C_RED}{_describe_core_error(error)[0]}{C_RESET}")
            if error.code in _STORE_LEVEL_CODES:
                return
            continue
        except _CORE_ERRORS as error:
            print(f"{C_RED}{_describe_core_error(error)[0]}{C_RESET}")
            return
        assigned.append(name)
    if assigned:
        print(f"  {C_GREEN}✓ Assigned{C_RESET} {', '.join(assigned)} to {C_CYAN}{project}{C_RESET}")


def _repl_projects(vault) -> None:
    print(f"{C_WHITE}Projects{C_RESET}")
    print(f"  {C_DIM}A project is a local repo or app folder that should receive selected secrets in its .env file.{C_RESET}")
    print(f"  {C_DIM}Typical flow: project add <path>  ->  project assign <path> OPENAI_API_KEY  ->  inject <path>{C_RESET}")
    print()
    projects = _project_summary(vault)
    if not projects:
        print(f"  {C_DIM}No projects linked yet. Use: project add <path>{C_RESET}")
        return
    for project in projects:
        keys = ", ".join(project["keys"]) if project["keys"] else "no assigned keys"
        print(f"  {C_CYAN}{project['path']}{C_RESET}\n    {len(project['keys'])} key(s): {keys}")


def _render_security_panel(vault) -> None:
    stale = []
    missing_backups = []
    for name, info in sorted(vault.items()):
        age = days_since(info.get("rotated") or info.get("created"))
        if age != float("inf") and age > 90:
            stale.append((name, int(age)))
        if not info.get("next_value"):
            missing_backups.append(name)
    print(f"{C_WHITE}Security / Health{C_RESET}")
    print(f"  {C_DIM}Healthy keys are fresh. Warning keys are aging toward rotation. Critical keys are overdue or risky.{C_RESET}")
    print(f"  {C_DIM}Backup staged means you already saved the next secret value and can promote it during rotation.{C_RESET}")
    print()
    print(f"  Stale keys: {len(stale)}")
    print(f"  Missing backup slots: {len(missing_backups)}")
    if stale:
        print("  Needs rotation: " + ", ".join(f"{name} ({age}d)" for name, age in stale[:5]))
    if missing_backups:
        print("  No backup staged: " + ", ".join(missing_backups[:5]))


def _repl_agents(vault, password, vault_key, rest=None) -> None:
    rest = rest or []
    import pushkey_agent_tokens as _at
    action = rest[0].lower() if rest else "help"
    if action in {"help", "about"}:
        _print_agent_help()
        print()
        print(f"  {C_CYAN}agents list{C_RESET}                 show existing tokens")
        print(f"  {C_CYAN}agents create NAME scopes{C_RESET} create a token, e.g. agents create builder read,inject")
        print(f"  {C_CYAN}agents revoke TOKEN_ID{C_RESET}     revoke a token by id")
        return
    if action == "list":
        tokens = _at.list_tokens()
        if not tokens:
            print(f"  {C_DIM}No agent tokens yet.{C_RESET}")
            return
        for token in tokens:
            scopes = ",".join(token.get("scopes", []))
            print(f"  {C_CYAN}{token['id']}{C_RESET}  {token['name']}  [{scopes}]")
        return
    if action == "create":
        if password is None:
            print(f"{C_RED}Master password session required to create tokens.{C_RESET}")
            return
        if len(rest) < 3:
            print(f"{C_RED}Usage: agents create <name> read,write,inject{C_RESET}")
            return
        name = rest[1]
        scopes = [scope.strip() for scope in rest[2].split(",") if scope.strip()]
        ok, result, token_id = _at.create_token(name, scopes, vault_key)
        if not ok:
            print(f"{C_RED}{result}{C_RESET}")
            return
        print(f"  {C_GREEN}✓ Created token{C_RESET} {C_CYAN}{token_id}{C_RESET}")
        print(f"  {result}")
        return
    if action == "revoke":
        if password is None:
            print(f"{C_RED}Master password session required to revoke tokens.{C_RESET}")
            return
        if len(rest) < 2:
            print(f"{C_RED}Usage: agents revoke <token_id>{C_RESET}")
            return
        if not _at.revoke_token(rest[1]):
            print(f"{C_RED}Token not found.{C_RESET}")
            return
        print(f"  {C_GREEN}✓ Revoked token{C_RESET} {C_CYAN}{rest[1]}{C_RESET}")
        return
    print(f"{C_RED}Usage: agents [list|create|revoke]{C_RESET}")


#: Shell commands any session may run, whatever its token scopes.
_SHELL_ALWAYS = frozenset({"help", "about", "exit", "quit", "app", "desktop"})

#: Scopes each shell command needs (the same meaning as _COMMAND_SCOPES). A command that
#: is in neither table is refused to a token: the gate fails closed.
_SHELL_SCOPES = {
    "get": ("read",), "list": ("read",), "status": ("read",), "copy": ("read",),
    "projects": ("read",), "security": ("read",), "where": ("read",), "dashboard": ("read",),
    "add": ("write",), "rotate": ("write",), "delete": ("write",),
    "set-backup": ("write",), "import": ("write",),
    "inject": ("inject",), "sync": ("inject",),
    "connect": ("write", "inject"),
}
_SHELL_MASTER_ONLY = frozenset({"agents"})


def _shell_required_scopes(cmd, rest):
    """The scopes a shell command needs: a tuple, ``_MASTER_ONLY`` or None (unmapped)."""
    if cmd in _SHELL_ALWAYS:
        return ()
    if cmd in _SHELL_MASTER_ONLY:
        return _MASTER_ONLY
    if cmd == "project":
        action = rest[0].lower() if rest else ""
        if action in ("add", "remove", "dismiss-notice"):
            return _MASTER_ONLY
        if action == "assign":
            return ("write",)  # the same scope as the local API's assign route
        if action == "inject":
            return ("inject",)
        return ("read",)  # list, or the usage line
    if cmd == "inject" and "--all" in rest:
        return _MASTER_ONLY
    if cmd == "add" and "--project" in rest:
        return ("write", "inject")
    return _SHELL_SCOPES.get(cmd)


#: Shell commands that run the CLI command of the same name, so the two never drift apart.
_SHELL_DELEGATED = frozenset({"connect", "where", "sync", "set-backup", "import"})


def _shell_delegate(cmd, rest, vault, password, vault_key, scopes):
    """Run a CLI command from the shell; its argument errors and exits end only that command."""
    try:
        parser = _build_parser()
        args = parser.parse_args([cmd, *rest])
        if args.command == "add" and args.here:
            print(f"{C_RED}add --here runs from a folder window, not inside the shell.{C_RESET}")
            return
        _check_add_usage(parser, args)
        # The raw words were gated cheaply already; the parsed args decide what really runs
        # (``--opt=value`` and the like), exactly as the one-shot CLI gates them.
        problem = _scope_problem(args.command, _scopes_needed(args.command, args), scopes)
        if problem:
            print(f"{C_RED}{problem}{C_RESET}", file=sys.stderr)
            return
        _run_command(args, vault, password, vault_key, scopes)
    except SystemExit:
        pass


def _handle_repl_command(cmd, rest, vault, password, vault_key, app_proc, scopes=None):
    """Gate one shell command by the session's token scopes, then run it.

    ``scopes`` is None for a master-password session (never gated). A refusal prints the
    same message the CLI gives and leaves the shell running.
    """
    cmd = _SHELL_ALIASES.get(cmd, cmd)
    if _words_carry_value(cmd, rest):
        print(
            f"{C_RED}Values typed here are saved to history. "
            f"Use `{cmd} NAME` and enter the value hidden.{C_RESET}",
            file=sys.stderr,
        )
        return app_proc
    problem = _scope_problem(cmd, _shell_required_scopes(cmd, rest), scopes)
    if problem:
        print(f"{C_RED}{problem}{C_RESET}", file=sys.stderr)
        return app_proc
    try:
        return _dispatch_repl_command(cmd, rest, vault, password, vault_key, app_proc, scopes)
    except SystemExit:
        return app_proc  # a command's own exit must not end the shell


def _dispatch_repl_command(cmd, rest, vault, password, vault_key, app_proc, scopes=None):
    if cmd in ("exit", "quit"):
        return False
    if cmd in ("help", "about"):
        _print_help()
        return app_proc
    if cmd == "agents":
        _repl_agents(vault, password, vault_key, rest)
        return app_proc
    if cmd == "projects":
        _repl_projects(vault)
        return app_proc
    if cmd == "project":
        usage = f"{C_RED}Usage: project [add PATH [--name N]|remove PATH|assign PATH KEYS...|inject PATH|list|dismiss-notice]{C_RESET}"
        action = rest[0].lower() if rest else ""
        if action == "add" and len(rest) == 2:
            _repl_project_add(rest[1])
        elif action == "add" and len(rest) == 4 and rest[2] == "--name":
            _repl_project_add(rest[1], name=rest[3])
        elif action == "remove" and len(rest) == 2:
            _repl_project_remove(vault, password, rest[1], vault_key)
        elif action == "assign" and len(rest) >= 3:
            _repl_project_assign(vault, password, rest[1], rest[2:], vault_key)
        elif action == "inject" and len(rest) >= 2:
            _repl_inject(vault, password, rest[1], vault_key)
        elif action == "list" and len(rest) == 1:
            _repl_projects(vault)
        elif action == "dismiss-notice" and len(rest) == 1:
            _shell_delegate("project", rest, vault, password, vault_key, scopes)
        else:
            print(usage)
        return app_proc
    if cmd in _SHELL_DELEGATED:
        _shell_delegate(cmd, rest, vault, password, vault_key, scopes)
        return app_proc
    if cmd == "security":
        _render_security_panel(vault)
        return app_proc
    if cmd == "desktop":
        _launch_desktop_app()
        return app_proc
    if cmd == "status":
        _render_dashboard(vault)
        return app_proc
    if cmd == "list":
        f = None
        if rest and rest[0] in ("healthy", "warning", "critical"):
            f = rest[0]
        elif rest and rest[0] == "--status" and len(rest) > 1:
            f = rest[1]
        _repl_list(vault, f)
        return app_proc
    if cmd == "get":
        if not rest:
            print(f"{C_RED}Usage: get NAME{C_RESET}")
        else:
            _repl_get(vault, rest[0].upper())
        return app_proc
    if cmd == "copy":
        if not rest:
            print(f"{C_RED}Usage: copy NAME{C_RESET}")
        else:
            _repl_copy(vault, rest[0].upper())
        return app_proc
    if cmd == "add":
        if rest:
            _shell_delegate("add", rest, vault, password, vault_key, scopes)
        else:
            _repl_add(vault, password, vault_key)
        return app_proc
    if cmd == "rotate":
        if not rest:
            print(f"{C_RED}Usage: rotate NAME{C_RESET}")
        else:
            _repl_rotate(vault, password, rest[0].upper(), vault_key, scopes)
        return app_proc
    if cmd == "delete":
        if not rest:
            print(f"{C_RED}Usage: delete NAME{C_RESET}")
        else:
            _repl_delete(vault, password, rest[0].upper(), vault_key)
        return app_proc
    if cmd == "inject":
        if any(word.startswith("--") for word in rest):
            _shell_delegate("inject", rest, vault, password, vault_key, scopes)
        else:
            _repl_inject(vault, password, rest[0] if rest else None, vault_key)
        return app_proc
    if cmd == "app":
        if app_proc and app_proc.poll() is None:
            print(f"  {C_DIM}App already running.{C_RESET}")
            return app_proc
        return _cmd_app(blocking=False)
    print(f"{C_RED}Unknown command. Type help.{C_RESET}")
    return app_proc


def _print_agent_help():
    print(f"{C_WHITE}Agent tokens{C_RESET}")
    print("An agent token is a scoped credential for an AI agent, CI job, or local automation flow.")
    print("Use a scoped pk_agent_... token when something should access the vault without the master password.")
    print("If a token is no longer needed, revoke it and that automation path immediately loses access.")
    print("")
    scopes = [
        ("read", "list keys, get a value, check status/health"),
        ("write", "add, rotate, delete, import, or stage backup values"),
        ("inject", "write assigned secrets into a local project .env file"),
    ]
    w = max(len(name) for name, _desc in scopes)
    for name, desc in scopes:
        print(f"  {C_CYAN}{name.ljust(w)}{C_RESET}  {C_DIM}{desc}{C_RESET}")
    print()
    print(f"{C_WHITE}Where agentic access works{C_RESET}")
    surfaces = [
        ("CLI", "pushkey --token pk_agent_... list --json"),
        ("MCP", 'unlock_vault("pk_agent_...") then call list_keys / inject_env / rotate_to_backup'),
        ("Local API", 'POST /api/unlock with {"password": "pk_agent_..."}'),
    ]
    w = max(len(name) for name, _desc in surfaces)
    for name, example in surfaces:
        print(f"  {C_CYAN}{name.ljust(w)}{C_RESET}  {C_DIM}{example}{C_RESET}")
    print()
    print(f"{C_DIM}Tip: use plaintext write tools only for short-lived dev/test keys. For long-lived production keys, prefer the local CLI so the secret never enters chat context.{C_RESET}")


def _print_help():
    print(f"{C_WHITE}What Pushkey does{C_RESET}")
    print("Pushkey helps developers keep API keys local, encrypted, organized by project, and ready to inject into .env files.")
    print()

    print(f"{C_WHITE}Vault commands{C_RESET}")
    rows = [
        ("list [filter]",     "show all keys (filter: healthy|warning|critical)"),
        ("get NAME",          "print key value"),
        ("copy NAME",         "copy to clipboard (clears in 30s)"),
        ("add NAME [--project PATH ...]", "add a new key (the value is prompted, hidden); --project also connects it"),
        ("connect NAME --project PATH", "connect a key to a variable in a project env file"),
        ("where NAME",        "show where a key is connected and whether each file is up to date"),
        ("sync [NAME]",       "rewrite connected env files with current key values"),
        ("rotate NAME",       "rotate key value and update its connected files"),
        ("delete NAME",       "delete a key"),
        ("inject [PATH]",     "write the keys connected to a project into its env files"),
        ("projects",          "list linked projects and connected keys"),
        ("project add PATH",  "register a project folder (master password only)"),
        ("project remove PATH", "unregister a project and disconnect its keys (master password only)"),
        ("project assign PATH KEYS...", "connect one or more keys to a registered project without writing"),
        ("agents",            "list/create/revoke agent tokens"),
        ("security",          "show stale keys and missing backup coverage"),
        ("app / desktop",     "launch the web app or desktop app"),
        ("status",            "re-render the branded command center"),
        ("about",             "show this guide again"),
        ("exit / quit",       "exit REPL"),
    ]
    w = max(len(r[0]) for r in rows)
    for cmd, desc in rows:
        print(f"  {C_CYAN}{cmd.ljust(w)}{C_RESET}  {C_DIM}{desc}{C_RESET}")
    print()

    print(f"{C_WHITE}Common workflows{C_RESET}")
    workflows = [
        "Add a secret: add  → save OPENAI_API_KEY once, encrypted locally",
        "Use a secret: get OPENAI_API_KEY  or  copy OPENAI_API_KEY",
        "Connect a key: connect OPENAI_API_KEY --project .  → choose the env file and variable, then confirm",
        "Inject project env: inject .  → write the keys connected to the current repo into its env files",
        "Rotate a key: rotate OPENAI_API_KEY  → replace the live value and keep metadata updated",
    ]
    for line in workflows:
        print(f"  {C_DIM}{line}{C_RESET}")
    print()

    _print_agent_help()


def _repl(args):
    _s.ensure_vault_dir()
    if not _s.VAULT_FILE.exists():
        print(f"{C_RED}No vault found. Run: pushkey init{C_RESET}", file=sys.stderr)
        sys.exit(1)
    password = _get_password(args)
    vault, _vk = load_vault(password)
    if vault is None:
        print(f"{C_RED}Error: wrong master password{C_RESET}", file=sys.stderr)
        sys.exit(1)
    _run_repl_session(vault, password, _vk)


if __name__ == "__main__":
    main()
