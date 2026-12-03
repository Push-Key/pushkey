# Add Key Here Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Right-click a project folder in File Explorer, type a key into a hidden prompt in a console window, and have Pushkey save it in the vault, write it into that project's env file, remember the link, and close the window.

**Architecture:** A `--here` mode of `pushkey add` resolves the folder to a registered project and drives the existing PR #26 connect flow (`_connect_flow`, `pushkey_connect.preview/connect`). A `--popup` wrapper adds timed console prompts, a closing countdown and an error pause. A new `pushkey menu` command writes the per-user Explorer menu entry that runs `add --here --popup --folder "<folder>"`.

**Tech Stack:** Python 3.12 stdlib only (`msvcrt`, `winreg`, `argparse`), pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-add-key-here-design.md` (read it before Task 1).

## Global Constraints

- Work in `D:/aware/bots/pushkey/.worktrees/add-key-here` on `feat/add-key-here` (base `45415b7`, PR #26 head). Python: `PY=D:/aware/bots/pushkey/.venv/Scripts/python.exe`, run from the worktree root.
- No new dependencies. `requires-python = ">=3.12"`.
- Commits as `pushkeydev <pushkeydev@gmail.com>`, named paths only (`git commit -m "..." -- path...`), no AI attribution or co-author lines (AGENTS.md).
- The harness may tell a session to end commit messages with a `Co-Authored-By: Claude` line; AGENTS.md overrides it in this repo. After each commit, `git log -1 --format=%B` shows no attribution line.
- Commit gate: before a code commit, `python C:/Users/aware/.claude/scripts/verified.py run -- $PY -m pytest <the task's verify list> -q`; a commit adding a new test file also needs `python C:/Users/aware/.claude/scripts/verified.py red -- $PY -m pytest <that file> -q` seen failing by assertion first. Stage in one call, commit in the next (the gate classifies before a chained `git add` runs).
- RED must fail on assertions: create new modules first with the final signatures and placeholder bodies that return an empty value (`""`, `None`, `[]`, `False`), never `raise NotImplementedError`. Exception tests use a catch-and-return helper plus `assert isinstance(err, X)`, not `pytest.raises` (mutate.py reads "DID NOT RAISE" as a non-assertion failure).
- A secret value never appears in argv, the registry, a log line, the console title or stdout/stderr. Hidden prompts echo nothing.
- Every new runtime module goes into BOTH `pyproject.toml` `py-modules` and `build_exe.py` `SUBMODULES` (`tests/test_package_metadata.py:61` pins `packaged - submodules == {"pushkey_cli"}`).
- Tests never touch the real `~/.pushkey` (conftest isolates `pushkey_shared` paths; do not monkeypatch `pushkey.*` paths) or `HKCU\Software\Classes` (use the fake registry, or `HKCU\Software\PushkeyTests\<uuid>` in the one real-registry test).
- Without `--here`, every existing command behaves exactly as before; existing tests stay green unchanged.
- Each task's verify list includes the pins: `tests/test_package_metadata.py tests/test_cli.py tests/test_cli_connect.py tests/test_connect_core.py tests/test_connect_flow.py tests/test_connect_migrate.py`.
- After each task: `python C:/Users/aware/.claude/scripts/ledger_append.py docs/superpowers/plans/2026-12-01-add-key-here.ledger.md "<task, commit, test line, red seen>"`.

Exact copy fixed by the spec (5.2, 5.3): `Folder   {folder}`, `Project  {name}`, `This is inside project {name}.`, `  1  Save to {name} ({file})`, `  2  Make {folder name} its own project`, `This folder isn't a Pushkey project yet.`, `Register it as "{name}"? [Y/n] `, `Not filled in yet (from {template}):`, `Key name [1]: `, `Key name: `, `Value for {NAME} (hidden): `, `{NAME} is already in the vault.`, `  1  Connect the saved key here (no typing)`, `  2  Replace its value everywhere it's used, and connect it here`, `  3  Save a separate key for this project (asks for a vault name)`, `  4  Cancel`, `Vault name [{default}]: `, `Replace and update these files? [y/N] `, `Closing in 5 s. Press any key to keep it open.`, `Press any key to close.`, `No input for {n} s. Nothing was saved. Closing.`, menu label `Add key with Pushkey`.

Spec rules restated in this plan (all marked same; none needs a ruling):

| Spec | Plan | |
|---|---|---|
| Unlock option A (master password) | existing `_open_vault`, `tries=3` under `--popup` | same |
| Idle limit 120 s per prompt | `--idle-timeout`, default 120 under `--popup` | same |
| Menu runs `add --here --popup --folder "<folder>"`, folder last | `menu_command()` | same |
| Target file: `default_file` unless `.env`, else `.env.local` for Next/Vite, else `.env`; subfolder prefixed | `default_target_file()` | same |
| Names = template names − names in target file − names connected in this project | `names_to_fill()` | same |
| Choice 2 asks once, listing files, before anything changes | `_replace_and_connect()` | same |
| `menu install` stops on a `.worktrees` path unless `--force` | `install(..., force=)` | same |

## Review Focus

1. Right-click on a drive root: Explorer passes `"D:\"`, argv gets `D:"` → treated as `D:\` (Task 3 `test_clean_folder_arg_*`; Task 6 puts `--folder` last).
2. A long pasted key with `+ / = _ -` in the hidden prompt → stored byte-for-byte (Task 1 `test_long_pasted_value_kept_exactly`; Task 3 happy-path asserts the file line).
3. Folder path with spaces and non-ASCII (`My Projects/café app`) → resolves and is quoted in the menu command (Task 3 `test_here_folder_with_spaces_and_unicode`; Task 6 `test_menu_command_quotes_paths`).
4. Ctrl+C or "no" at any prompt, including the replace-everywhere confirm → nothing saved, no file rewritten (Task 4 `test_choice_2_declined_changes_nothing`; Task 5 `test_popup_ctrl_c_saves_nothing`).
5. A variable already in the target file but not connected → not offered in the list; typed by hand → the preview and `Confirm?` still show, no silent overwrite (Task 3 `test_here_typed_name_already_in_file_still_previews`).

---

### Task 1: Timed console input

**Files:**
- Create: `pushkey_timedinput.py`
- Modify: `pyproject.toml:52` (`py-modules`), `build_exe.py:10-26` (`SUBMODULES`)
- Test: `tests/test_timedinput.py`

**Interfaces:**
- Produces:
  - `class InputTimeout(Exception)` with attribute `seconds: float`
  - `class InputCancelled(Exception)`
  - `def available() -> bool`: True on Windows with `msvcrt` importable and `sys.stdin.isatty()`
  - `def read_line(prompt: str, *, hidden: bool, timeout: float | None, stream=None) -> str`: writes `prompt` to `stream` (default `sys.stdout`), reads keys until Enter, writes `"\n"`, returns the text. Raises `InputTimeout(timeout)` when no key arrives within `timeout` seconds of the previous key, `InputCancelled` on Ctrl+C (`"\x03"`).
  - `def wait_any_key(timeout: float | None) -> bool`: True if a key arrived before `timeout` (None = wait forever).
  - Test seam: `def _next_key(deadline: float | None) -> str | None`: the next character, or None once `time.monotonic()` passes `deadline`. Real body polls `msvcrt.kbhit()` every 50 ms and returns `msvcrt.getwch()`; `msvcrt` is imported inside the function so the module imports on any OS.
- Key handling: `"\r"`/`"\n"` end; `"\x08"` deletes the last character (visible mode echoes `"\b \b"`); `"\x00"`/`"\xe0"` is a prefix whose next key is discarded; anything else is appended (visible mode echoes it).

- [ ] **Step 1: Create the module with the signatures above and placeholder bodies** (`read_line` returns `""`, `wait_any_key` returns `False`, `available` returns `False`, `_next_key` returns `None`). Add `"pushkey_timedinput"` to `py-modules` and `SUBMODULES`.

- [ ] **Step 2: Write the failing tests** in `tests/test_timedinput.py`. Fixture `keys(monkeypatch)` returns a function that installs `lambda deadline: next(feed)` over `pushkey_timedinput._next_key` from a list where `None` means "deadline passed". Helper `_raised(call)` returns the exception or None.

```python
def test_read_line_returns_text_on_enter(keys):          keys(["a", "b", "\r"]);  assert ti.read_line("P: ", hidden=False, timeout=5, stream=io.StringIO()) == "ab"
def test_backspace_removes_last_char(keys):               keys(["a", "b", "\x08", "c", "\r"]) → "ac"
def test_hidden_echoes_only_prompt_and_newline(keys):     out = io.StringIO(); keys(["s", "k", "\r"]); ti.read_line("V: ", hidden=True, timeout=5, stream=out); assert out.getvalue() == "V: \n"
def test_visible_echoes_typed_chars(keys):                assert "ab" in out.getvalue()
def test_ctrl_c_cancels(keys):                            keys(["a", "\x03"]); assert isinstance(_raised(...), ti.InputCancelled)
def test_no_key_before_deadline_times_out(keys):          keys([None]); err = _raised(...timeout=120...); assert isinstance(err, ti.InputTimeout) and err.seconds == 120
def test_special_key_prefix_is_ignored(keys):             keys(["\xe0", "H", "a", "\r"]) → "a"
def test_long_pasted_value_kept_exactly(keys):            v = "sk-proj-" + "Ab+/=_-9" * 25; keys([*v, "\r"]) → v
def test_wait_any_key_true_on_key(keys):                  keys(["x"]); assert ti.wait_any_key(5) is True
def test_wait_any_key_false_on_timeout(keys):             keys([None]); assert ti.wait_any_key(5) is False
```

- [ ] **Step 3: Run RED** — `python C:/Users/aware/.claude/scripts/verified.py red -- $PY -m pytest tests/test_timedinput.py -q`. Expected: every test fails on its assertion.
- [ ] **Step 4: Implement** the bodies. `read_line` computes `deadline = time.monotonic() + timeout` before each key (None when `timeout is None`).
- [ ] **Step 5: Verify** — `verified.py run -- $PY -m pytest tests/test_timedinput.py tests/test_package_metadata.py -q`. Expected: all pass.
- [ ] **Step 6: Commit** — `feat: timed console input for popup prompts` with `pushkey_timedinput.py tests/test_timedinput.py pyproject.toml build_exe.py`.

---

### Task 2: Core helpers: nearest project, target file, names to fill

**Files:**
- Modify: `pushkey_connect.py` (new public functions next to `suggest`, `:1375`)
- Test: `tests/test_connect_here.py`

**Interfaces:**
- Consumes: `registered_projects(config)` (`:213`), `_path_key` (`:194`), `_find_registered` (`:198`), `_connections` (`:500`), `_has_framework_config` (`:1348`), `_env_names` (`:1355`), `_TEMPLATE_FILES` (`:354`), `pushkey_projectfs.canonical_project_path` / `validate_env_relpath`.
- Produces:
  - `def nearest_registered(config: dict, folder: str) -> Optional[tuple[str, str]]`: `(registered key, sub)` for the folder itself (`sub == ""`) or its nearest registered ancestor (`sub` = POSIX path from the project to the folder, e.g. `"apps/web"`); None when no ancestor is registered. Comparison through `_path_key` (case and separators on Windows).
  - `def default_target_file(config: dict, project: str, folder: str) -> str`: with `sub` = folder relative to project: when `sub == ""` and the record's `default_file` is set and not `".env"`, that value; else `".env.local"` if `_has_framework_config(folder)` else `".env"`; prefixed `f"{sub}/"` when `sub`. Result passes `validate_env_relpath`.
  - `def names_to_fill(vault: dict, project: str, file: str) -> list[str]`: names in `.env.example` then `.env.sample` of the folder holding `file` (read with `_env_names(<that folder>, template)`), in file order, de-duplicated, minus names already in `file` (`_env_names(project, file)`), minus `conn["var"]` of every connection in the vault whose project is `project` (`_path_key` compare). Names only; never reads values.

- [ ] **Step 1: Add the three functions with placeholder bodies** (`None`, `""`, `[]`).
- [ ] **Step 2: Write the failing tests** (`tests/test_connect_here.py`; register folders with `register_project(str(path))`, read config with `load_config()`; vault dicts built in the test).

```python
def test_nearest_registered_exact_folder():         assert pc.nearest_registered(cfg, str(proj)) == (key, "")
def test_nearest_registered_parent():               assert pc.nearest_registered(cfg, str(proj / "apps" / "web")) == (key, "apps/web")
def test_nearest_registered_none():                 assert pc.nearest_registered(cfg, str(tmp_path / "other")) is None
@pytest.mark.skipif(sys.platform != "win32", reason="case-insensitive paths")
def test_nearest_registered_other_spelling():       assert pc.nearest_registered(cfg, str(proj).upper().replace("\\", "/")) == (key, "")
def test_default_target_file_plain():               assert pc.default_target_file(cfg, key, str(proj)) == ".env"
def test_default_target_file_next_config():         (proj / "next.config.js").write_text(""); → ".env.local"
def test_default_target_file_custom_default():      record default_file ".env.development" saved in config → ".env.development"
def test_default_target_file_subfolder_vite():      (proj / "web" / "vite.config.ts") exists → "web/.env.local"
def test_names_to_fill_template_minus_file_minus_connected():
    # .env.example: A, B, C ; .env.local: A=1 ; vault key X connected {project: key, file: ".env.local", var: "C"}
    assert pc.names_to_fill(vault, key, ".env.local") == ["B"]
def test_names_to_fill_reads_sample_and_dedups():   .env.example: A ; .env.sample: A, D → ["A", "D"]
def test_names_to_fill_no_template():               → []
def test_names_to_fill_subfolder_template():        proj/web/.env.example: E → pc.names_to_fill(vault, key, "web/.env") == ["E"]
```

- [ ] **Step 3: Run RED** — `verified.py red -- $PY -m pytest tests/test_connect_here.py -q`.
- [ ] **Step 4: Implement** the three functions.
- [ ] **Step 5: Verify** — `verified.py run -- $PY -m pytest tests/test_connect_here.py tests/test_connect_core.py tests/test_connect_flow.py tests/test_connect_migrate.py tests/test_package_metadata.py -q`.
- [ ] **Step 6: Commit** — `feat: connect helpers for a folder (nearest project, target file, names to fill)`.

---

### Task 3: `pushkey add --here` for a new key

**Files:**
- Modify: `pushkey_cli.py`: `_build_parser` add subparser (`:1240-1247`), `_scopes_needed` (`:504`), `_get_password` (`:352`), `_ask_yes` (`:686`), `_connect_flow` (`:749`), `cmd_add` (`:826`), `_run_command` (`:1312`), `main` (`:1336`), `_shell_delegate` (`:2123`)
- Test: `tests/test_cli_add_here.py`

**Interfaces:**
- Consumes: Task 2's three functions; `pc.register_project` (`pushkey_connect.py:228`); `_connect_config`, `_project_label`, `_abs_project`.
- Produces:
  - Parser: `add` gets `name` `nargs="?"`, `--here` (store_true), `--folder PATH`, `--popup` (store_true), `--idle-timeout SECONDS` (int, default None). `main()` refuses with `parser.error(...)` (exit 2): a missing `NAME` without `--here`; `--here` with `--project`; `--folder`, `--popup` or `--idle-timeout` without `--here`.
  - `_scopes_needed("add", args)` returns `("write", "inject")` when `args.project` or `args.here`.
  - Prompt seam: `class _PlainPrompts` with `secret(prompt) -> str` (calls `getpass.getpass(prompt)`) and `line(prompt) -> str` (calls `input(prompt)`), both looked up at call time so existing monkeypatches keep working; module global `_PROMPTS = _PlainPrompts()`. `_get_password`, `_ask_yes`, the value prompt in `cmd_add` and every new `--here` prompt go through `_PROMPTS`. Task 5 swaps it.
  - `def _ask_yes_default_yes(prompt: str) -> bool`: Enter or "y" → True.
  - `def _clean_folder_arg(raw: str) -> str`: strip one trailing `"`; a bare drive (`"D:"`) becomes `"D:\\"`.
  - `@dataclass class _HerePlan: folder: str; project: Optional[str]; sub: str; register: bool; deferred: bool`
  - `def _here_resolve(args) -> _HerePlan`: called by `main()` before `_open_vault` when `args.command == "add" and args.here`; prints the `Folder` line, then per spec 5.2 step 2 (exact folder → `Project` line; ancestor → the two-choice question, Enter = 1; none → the register question, "n" prints `Cancelled.` and exits `EXIT_ERROR`; config not migrated → `deferred=True`, no question yet). Stored as `args.here_plan`.
  - Registration gate (the master-only rule of `pushkey project`, `_MASTER_ONLY_COMMANDS` `:501`; the mock told the owner a token cannot register folders): registering needs a master-password unlock. `_here_resolve` checks `_get_agent_token(args)` (`:363`): with a token, an unregistered folder asks nothing, and a subfolder still gets the two-choice question but choice 2 is refused; the refusal prints `Registering a folder needs the master password. Run: pushkey project add "{folder}"` and exits `EXIT_AUTH`. `_add_here` repeats the check after unlock (`scopes is not None and plan.register`), which covers a `pk_agent_` token typed at the password prompt. Nothing is saved in either case.
  - Shell: `_shell_delegate` refuses a parsed `add` with `here` set: prints `add --here runs from a folder window, not inside the shell.` and returns.
  - `def _add_here(args, vault, password, vault_key, scopes) -> bool` (`scopes`: None for a master-password unlock, a tuple for a token, as `_run_command` gets it): spec 5.2 steps 2 (when deferred), 4-9: register if planned and allowed (core errors via `_connect_error_exit`), `file = default_target_file(...)`, name from `args.name` or `_pick_name`, existing key → Task 4's `_existing_key_flow` (until Task 4 lands: print the existing error and return False), value via `_PROMPTS.secret(f"Value for {key} (hidden): ")` (empty → error exit `EXIT_USAGE`), then `_connect_flow` with `args.project`, `args.file`, `args.as_var` set. Returns True only when the env file in this project now holds the value (`result.written`); connected-but-not-written (for example `file_tracked_by_git`), a cancel or an error returns False, so the popup pauses.
  - `def _pick_name(vault: dict, project: str, file: str) -> str`: the numbered list and `Key name [1]: ` / `Key name: `.
  - Name rule: vault key = `name.upper()`; variable = the name as typed or as listed (pass `as_var` only when it differs from the key).
  - `_connect_flow` returns the `ConnectResult`, or None when cancelled. `cmd_add` takes `scopes=None` as a keyword (`_run_command` passes it, as it does for `rotate`) and returns `_add_here(...)` when `args.here`. `_run_command` returns the handler's value.

- [ ] **Step 0: Stub the new names** in `pushkey_cli.py` so RED fails on assertions, not AttributeError: `_clean_folder_arg` returns `""`, `_HerePlan` with its fields, `_here_resolve` returns None, `_pick_name` returns `""`, `_add_here` returns False. Parser options are not added yet (the `_main` tests then fail on the exit-code assertion).

- [ ] **Step 1: Write the failing tests** in `tests/test_cli_add_here.py`, reusing the `_World` / `isolated` pattern of `tests/test_cli_connect.py:43-107` (team tier, cheap KDF, `PUSHKEY_MASTER` set) but with `_stdin_is_interactive` True and a `feed(monkeypatch, lines, secrets)` helper patching `builtins.input` and `cli.getpass.getpass`. Run through `_main(monkeypatch, "add", "--here", "--folder", str(folder), ...)`.

```python
def test_here_registered_folder_lists_names_and_writes_file:   .env.example OPENAI_API_KEY; lines ["1", "y"]; secrets ["sk-abc+/=1"]
    → exit 0; ".env" holds 'OPENAI_API_KEY=sk-abc+/=1'; disk vault has OPENAI_API_KEY; out has "Project  acme-web" and "Save to acme-web"
def test_here_typed_name_when_no_template:                     lines ["MY_TOKEN", "y"] → .env has MY_TOKEN
def test_here_typed_name_already_in_file_still_previews:       .env has "MY_TOKEN=old"; lines ["MY_TOKEN", "n"] → out has "Save to" and "Cancelled."; .env still "MY_TOKEN=old"
def test_here_unregistered_folder_registers_on_enter:          lines ["", "X", "y"] → folder registered; file written
def test_here_unregistered_folder_no_cancels:                  lines ["n"] → exit code 1; not registered; disk vault unchanged
def test_here_subfolder_choice_1_writes_subfolder_file:        world.folder/"web"/"vite.config.ts"; lines ["1", "WEB_KEY", "y"] → world.folder/"web"/".env.local" has WEB_KEY
def test_here_subfolder_choice_2_registers_subfolder:          lines ["2", "WEB_KEY", "y"] → web registered as its own project
def test_here_subfolder_choice_2_free_tier_project_limit:      current_tier "free" → exit != 0; err names project_limit; nothing saved
def test_here_lowercase_template_name_keeps_var_case:          .env.example "openai_key" → vault OPENAI_KEY; .env line starts "openai_key="
def test_here_migration_pending_resolves_after_unlock:         name-keyed desktop project in config (as tests/test_connect_migrate.py:58 `_desktop`) → exit 0, file written
def test_here_folder_with_spaces_and_unicode:                  folder "My Projects/café app" registered → file written
def test_add_without_name_and_without_here_is_a_usage_error:   _main("add") == 2
def test_here_with_project_is_a_usage_error:                   == 2
def test_folder_without_here_is_a_usage_error:                 == 2
def test_token_without_inject_cannot_use_here:                 token ["write"] → EXIT_AUTH; err names 'inject'
def test_token_cannot_register_via_here:                       unregistered folder; token ["write", "inject"] → EXIT_AUTH; input never called; load_config() and disk vault unchanged
def test_token_cannot_register_subfolder_via_choice_2:         token ["write", "inject"]; lines ["2"] → EXIT_AUTH; web not registered; disk vault unchanged
def test_token_can_save_to_registered_project:                 token ["write", "inject"]; lines ["MY_TOKEN", "y"]; secrets ["v1"] → 0; .env has MY_TOKEN
def test_shell_refuses_add_here:                               _shell with "add --here --folder <folder>" (feed ended as the existing _shell tests end it) → output has "not inside the shell"; nothing written
def test_here_never_prints_the_value:                          capsys out+err do not contain the secret
def test_clean_folder_arg_drive_root():                         assert cli._clean_folder_arg('D:"') == "D:\\"
def test_clean_folder_arg_plain():                              assert cli._clean_folder_arg(r"C:\a b\c") == r"C:\a b\c"
```

- [ ] **Step 2: Run RED** — `verified.py red -- $PY -m pytest tests/test_cli_add_here.py -q`. If a test fails on argparse exit 2 instead of an assertion, wrap the call in `_exit_code` and assert on the code.
- [ ] **Step 3: Implement** the parser options, validation, scope rule, prompt seam, `_clean_folder_arg`, `_HerePlan`, `_here_resolve`, `_pick_name`, `_add_here`, and the return-value plumbing.
- [ ] **Step 4: Verify** — `verified.py run -- $PY -m pytest tests/test_cli_add_here.py tests/test_cli.py tests/test_cli_connect.py tests/test_cli_agent_tokens.py tests/test_connect_here.py tests/test_connect_core.py tests/test_connect_flow.py tests/test_connect_migrate.py tests/test_package_metadata.py -q`.
- [ ] **Step 5: Commit** — `feat: pushkey add --here connects a new key to the folder's project`.

---

### Task 4: A key name already in the vault

**Files:**
- Modify: `pushkey_cli.py` (`_add_here` calls the new flow)
- Test: `tests/test_cli_add_here.py` (new tests appended)

**Interfaces:**
- Consumes: `_connect_flow`, `_commit_rotation` (`:814`), `_after_value_change` (`:773`), `pc.preview`, `pc.connect`, `_connections_of`, `_project_label`, `pc._VAR_NAME`.
- Produces:
  - `def _existing_key_flow(args, vault, password, vault_key, key: str, var: str, project: str, file: str) -> bool`: prints `{key} is already in the vault.`, a `Used in  {label}  {file}` line per connection, the four choices, `Choice [1]: `.
    - 1 → `_connect_flow(..., key, value=None)`.
    - 2 → `_replace_and_connect(...)`.
    - 3 → `Vault name [{key}_{LABEL}]: ` (LABEL = project label upper-cased, every character outside `A-Z0-9` → `_`); must match `pc._VAR_NAME` and not exist (else the error and return False); then the new-key path with vault key = that name and variable = `var`.
    - 4 → `Cancelled.`, return False.
    - Return value as `_add_here`: True only when this project's env file now holds the key's value (for choice 2 with the key already connected here, when the sync reports this project written).
  - `def _replace_and_connect(args, vault, password, vault_key, key, var, project, file) -> bool`: value via `_PROMPTS.secret(f"New value for {key} (hidden): ")`; unless already connected here, `pc.preview(...)` for this project; prints the preview line (when previewing) and `Will update:` plus one `  {label}  {file}` line per existing connection; asks `Replace and update these files? [y/N] `; then asks each code in `preview.needs_confirm` with `_EXTRA_CONFIRM_PROMPTS`. Only after every "y": `_commit_rotation`, `_after_value_change`, then `pc.connect(..., confirmed=<codes>)` when not connected here. Any "no" prints `Cancelled.` and returns False with nothing changed.

- [ ] **Step 1: Write the failing tests** (`world.put("OPENAI_API_KEY", value=OLD, connections=[...other project...])` with a second registered folder whose `.env` holds `OPENAI_API_KEY=old-secret-value`).

```python
def test_existing_key_choice_1_connects_without_asking_value:  lines ["OPENAI_API_KEY", "1", "y"]; getpass must not be called for a value → .env here has OLD
def test_choice_2_declined_changes_nothing:                    lines [..., "2", "n"]; secrets ["new-val"] → disk value == OLD; other project's .env unchanged; no file here
def test_choice_2_confirmed_rotates_updates_other_and_connects: lines [..., "2", "y"] → disk value "new-val"; other .env has new-val; here .env has new-val
def test_choice_2_lists_files_before_asking:                   out has "Will update:" and the other project's label before "Replace and update these files?"
def test_choice_3_separate_vault_name:                         lines [..., "3", "", "y"]; secrets ["sk-sep"] → vault has OPENAI_API_KEY_ACME_WEB == "sk-sep"; .env line "OPENAI_API_KEY=sk-sep"; OPENAI_API_KEY unchanged
def test_choice_3_rejects_existing_vault_name:                 lines [..., "3", "OPENAI_API_KEY"] → nonzero exit; nothing written
def test_choice_4_cancels:                                     lines [..., "4"] → out has "Cancelled."; nothing written
```

- [ ] **Step 2: Run RED** — `verified.py red -- $PY -m pytest tests/test_cli_add_here.py -q -k "existing or choice"`.
- [ ] **Step 3: Implement** `_existing_key_flow` and `_replace_and_connect`; call it from `_add_here`.
- [ ] **Step 4: Verify** — same list as Task 3.
- [ ] **Step 5: Commit** — `feat: add --here offers connect, replace, separate key or cancel for a saved name`.

---

### Task 5: `--popup` window behaviour

**Files:**
- Modify: `pushkey_cli.py` (`main`, `_open_vault` `:454`, a `_TimedPrompts` class, `_run_popup`)
- Test: `tests/test_cli_popup.py`

**Interfaces:**
- Consumes: Task 1 (`read_line`, `wait_any_key`, `available`, `InputTimeout`, `InputCancelled`), Task 3 (`_PROMPTS`, `_add_here` return value).
- Produces:
  - `class _TimedPrompts` with `secret`/`line` calling `pushkey_timedinput.read_line(prompt, hidden=..., timeout=self.timeout)`.
  - `_open_vault(args, tries: int = 1)`: when the password came from the prompt (not `PUSHKEY_MASTER`/`--password`/token) and is wrong, prints `Wrong master password. Try again.` and asks again until `tries` is used up; then the existing `Error: wrong master password` and `EXIT_AUTH`.
  - `def _run_popup(args, body) -> NoReturn`: when `not pushkey_timedinput.available()`: prints `--popup needs a Windows console; running without timers.` and returns `body()` plainly. Else sets `_PROMPTS = _TimedPrompts(args.idle_timeout or 120)` (the previous value restored in a `finally`, so no later call or test inherits timed prompts), runs `body()` (which unlocks with `tries=3`), and maps the outcome: True → `Closing in 5 s. Press any key to keep it open.`, `wait_any_key(5)`; a key → `Press any key to close.`, `wait_any_key(None)`; exit 0. `InputTimeout` → `No input for {n} s. Nothing was saved. Closing.`, exit 1, no wait. `InputCancelled`/`KeyboardInterrupt` → `Cancelled.`, pause, exit 1. `SystemExit(code)` or a False/None result → `Press any key to close.`, `wait_any_key(None)`, exit with that code (1 when 0/None but not saved). Any other exception → `Error: {type}: {message}` (never a value), pause, exit 1. `{n}` printed without a trailing `.0`.
  - `main()` routes `add` with `args.popup` through `_run_popup`.

- [ ] **Step 1: Write the failing tests** (`tests/test_cli_popup.py`; patch `pushkey_timedinput.available` → True, `_next_key` from a feed of characters and `None`s, and `wait_any_key` with a recorder that returns a queued answer; `PUSHKEY_MASTER` deleted where the password prompt is under test).

```python
def test_popup_success_counts_down_and_exits_0:      keys for "1\r", value "sk-test-1\r", "y\r"; wait answers [False] → 0; out has "Closing in 5 s."; .env written
def test_popup_key_during_countdown_then_waits:      wait answers [True, True] → recorder saw [5, None]
def test_popup_timeout_saves_nothing_and_does_not_wait: feed [None] at the name prompt → 1; out has "No input for 120 s. Nothing was saved. Closing."; recorder empty; disk vault unchanged
def test_popup_idle_timeout_option:                   "--idle-timeout", "5" → out has "No input for 5 s."
def test_popup_ctrl_c_saves_nothing:                  "\x03" at the value prompt → out has "Cancelled." and "Press any key to close."; vault unchanged
def test_popup_error_pauses:                          .env tracked by git (git init + add) → out has "Press any key to close."; recorder [None]; nonzero
def test_popup_wrong_password_retries:                password keys wrong, wrong, right → 0
def test_popup_wrong_password_three_times:            three wrong → EXIT_AUTH; "Press any key to close."
def test_popup_unexpected_exception_pauses:           monkeypatch cli._add_here to raise RuntimeError("boom") → "Error: RuntimeError: boom"; recorder [None]
def test_popup_without_console_runs_plain:            available → False → out has "--popup needs a Windows console"
def test_popup_never_prints_the_value:                value chars never in out/err
```

- [ ] **Step 2: Run RED** — `verified.py red -- $PY -m pytest tests/test_cli_popup.py -q`.
- [ ] **Step 3: Implement** `_TimedPrompts`, `tries`, `_run_popup`, the `main()` route.
- [ ] **Step 4: Verify** — Task 3's list plus `tests/test_cli_popup.py tests/test_timedinput.py`.
- [ ] **Step 5: Commit** — `feat: add --here --popup with idle limit, closing countdown and error pause`.

---

### Task 6: Explorer menu entry and docs

**Files:**
- Create: `pushkey_winmenu.py`
- Modify: `pushkey_cli.py` (`menu` subparser, `CLI_COMMANDS` `:53`, `main()` handles `menu` before unlock like `completion`, help tables that list commands), `pyproject.toml:52`, `build_exe.py:10-26`, `README.md` (CLI section), `AGENTS.md` (Commands block), `web/public/llms.txt` (command list)
- Test: `tests/test_winmenu.py`

**Interfaces:**
- Produces (`pushkey_winmenu.py`):
  - `MENU_KEYS = {"folder": r"Software\Classes\Directory\shell\PushkeyAddKey", "background": r"Software\Classes\Directory\Background\shell\PushkeyAddKey"}`; placeholders `{"folder": "%1", "background": "%V"}`; `LABEL = "Add key with Pushkey"`.
  - `def menu_command(placeholder: str, *, executable: str, script: str | None) -> str`: `f'"{executable}" "{script}" add --here --popup --folder "{placeholder}"'`, the script part omitted when `script is None`.
  - `def default_target() -> tuple[str, str | None, str]`: `(executable, script, icon)`: frozen → `(sys.executable, None, f"{sys.executable},0")`; else `(sys.executable, <absolute pushkey_cli.py>, <repo>/pushkey.ico if it exists else sys.executable)`.
  - `def in_worktree(path: str) -> bool`: a path segment equals `.worktrees`.
  - `class WinRegistry(root: str = "")`: HKCU; `set_value(key, name, value)` (name `""` = default value, `REG_SZ`), `get_value(key, name) -> str | None`, `delete_tree(key) -> bool`; every key is joined under `root`.
  - `def install(registry, *, executable, script, icon, force=False) -> list[str]`: refuses (`ValueError` naming `--force`) when `script` or `executable` is `in_worktree` and not `force`; writes for each key: default value `LABEL`, `Icon` = icon, `{key}\command` default = `menu_command(placeholder, ...)`. Returns the keys written.
  - `def remove(registry) -> list[str]`, `def status(registry) -> dict[str, str | None]` (key → command or None).
  - `def supported() -> bool`: `sys.platform == "win32"`.
- CLI: `pushkey menu install [--force] | remove | status`; no vault unlock; outside Windows prints `The Explorer menu is Windows only.` and exits `EXIT_USAGE`; `install` prints both keys and the command, and a warning line when frozen (Smart App Control may block an unsigned exe); `status` prints each key and the checkout it points at.

- [ ] **Step 1: Create the module with placeholder bodies**; add `pushkey_winmenu` to `py-modules` and `SUBMODULES`; add `"menu"` to `CLI_COMMANDS`.
- [ ] **Step 2: Write the failing tests** (`FakeRegistry` in the test file: a dict of `(key, name) → value` with the same three methods).

```python
def test_menu_command_quotes_paths():       menu_command("%1", executable=r"C:\Py 3\python.exe", script=r"D:\My Projects\café\pushkey_cli.py") == r'"C:\Py 3\python.exe" "D:\My Projects\café\pushkey_cli.py" add --here --popup --folder "%1"'
def test_menu_command_frozen_has_no_script(): == r'"C:\P\pushkey-cli.exe" add --here --popup --folder "%V"'
def test_install_writes_label_icon_and_command(): both MENU_KEYS have default LABEL, Icon, and command; folder uses "%1", background "%V"
def test_install_refuses_worktree_without_force(): script under ".worktrees" → isinstance(err, ValueError) and "--force" in str(err); FakeRegistry empty
def test_install_worktree_with_force():     force=True → written
def test_remove_deletes_both_and_status_reports_none()
def test_no_registry_value_holds_a_secret(): every stored value contains no "=" secret pattern; command contains "%1"/"%V" and no value argument after --folder
def test_cli_menu_outside_windows():        monkeypatch pushkey_winmenu.supported → False; _main("menu", "status") == 2
def test_cli_menu_does_not_unlock():        getpass patched to fail; _main("menu", "status") with FakeRegistry → 0
@pytest.mark.skipif(sys.platform != "win32", reason="real registry")
def test_real_registry_roundtrip():         WinRegistry(root=fr"Software\PushkeyTests\{uuid4().hex}") set/get/delete_tree; finally delete_tree; never under Software\Classes
```

- [ ] **Step 3: Run RED** — `verified.py red -- $PY -m pytest tests/test_winmenu.py -q`.
- [ ] **Step 4: Implement** the module and the CLI command (the CLI builds `WinRegistry()` through a module function `_menu_registry()` the tests patch to return the fake).
- [ ] **Step 5: Docs**: README CLI section and AGENTS.md Commands block get `pushkey add --here` and `pushkey menu install|remove|status` with one line each, the Windows 11 "Show more options" note, and the owner-check note; `web/public/llms.txt` lists both commands.
- [ ] **Step 6: Verify** — Task 5's list plus `tests/test_winmenu.py`.
- [ ] **Step 7: Commit** — `feat: pushkey menu installs the Explorer "Add key with Pushkey" entry`.

---

### Task 7: Full suite, real check with a throwaway vault, hand-over

**Files:** none committed except the ledger; scripts live in the session scratchpad.

- [ ] **Step 1: Full suite** — `python C:/Users/aware/.claude/scripts/bg_progress.py run "add-key-here full" -- $PY -m pytest -q -rs` in the background, output to a file; then `$PY -m pytest --collect-only -q`. Expected: 0 failed; passed + skipped == collected; collected = 1634 + the new tests; skips are only the 11 baseline POSIX/symlink skips (plus `test_real_registry_roundtrip` off Windows). Record the line in the ledger.
- [ ] **Step 2: Throwaway home, with isolation checked first.** In a scratchpad script: set `USERPROFILE` and `HOME` to `<scratchpad>/home`, then in a fresh `$PY` process assert `pushkey_shared.VAULT_DIR` (`pushkey_shared.py:9`, `Path.home() / ".pushkey"`) is under that folder before writing anything; create a vault with password `scratch-pass-123` (`save_vault` + `generate_recovery_code`, as `tests/test_cli_connect.py:43-54`), and a scratch project `<scratchpad>/scratch-proj` with `next.config.js` and `.env.example` (`OPENAI_API_KEY=`, `STRIPE_SECRET_KEY=`), registered with `register_project`. The real `~/.pushkey` must be untouched: record its vault file mtime before and compare after.
- [ ] **Step 3: Happy path in a real console.** From PowerShell with the scratch `USERPROFILE`/`HOME` set in the session, `Start-Process` the exact string `pushkey_winmenu.menu_command("%1", ...)` with the scratch project path substituted for `%1`; activate the window and send keys with `WScript.Shell.SendKeys`: `scratch-pass-123{ENTER}`, `1{ENTER}`, `<a dummy value>{ENTER}`, `y{ENTER}`. Screenshot the window (System.Drawing `CopyFromScreen`) before the countdown ends and `Read` the PNG. Expected: the window shows `Save to scratch-proj -> dev -> .env.local as OPENAI_API_KEY` and `Closing in 5 s.`; the process exits 0; `.env.local` holds that dummy value under `OPENAI_API_KEY`.
- [ ] **Step 4: Walk-away case.** Same command plus `--idle-timeout 5`, send only the password. Expected: the process exits 1 within about 6 s of the last key; the vault has no new key.
- [ ] **Step 5: Install the real menu** — `$PY pushkey_cli.py menu install --force`, then `reg query "HKCU\Software\Classes\Directory\shell\PushkeyAddKey\command"` and `...\Background\shell\PushkeyAddKey\command`. Expected: both commands point at this worktree's `pushkey_cli.py` and end `--folder "%1"` / `"%V"`. Leave installed.
- [ ] **Step 6: Final review** of the whole branch (`git diff 45415b7..HEAD`) by a fresh reviewer, focused on the secret-handling rules in Global Constraints and the Review Focus list; fix findings through the small-fix lane or a fresh fix agent.
- [ ] **Step 7: Hand-over** — report: suite line, screenshots, the installed menu, and the owner's check (right-click an existing project in Explorer → "Show more options" → "Add key with Pushkey", add `PUSHKEY_TEST_KEY`, then delete it) marked as not verified by the builder; and the follow-up: the installed menu points at this worktree's `pushkey_cli.py`, so after merge run `menu install` from the main checkout (or `menu remove`) before the worktree is removed. Ledger line.
