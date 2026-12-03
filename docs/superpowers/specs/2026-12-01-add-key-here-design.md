# Add key here: right-click a project folder, type the key, done

Status: draft for owner approval (2026-12-01).
Base: branch `feat/add-key-here`, cut from `feat/add-and-connect` at `45415b7` (PR #26,
open, not merged; the local branch is one commit ahead of `origin`). Line references are
to that commit. Mock the owner reviewed: https://claude.ai/artifact/WooZAj796q5MxpWuQUL6D9
(three boards: step by step, what if, unlock options).

## 1. Why

The owner wants the convenience of a standalone "Add Key" helper they had (a `.cmd` that
opens a terminal, asks for a secret with a hidden prompt, and pushes it to Vercel), but
built into Pushkey and aimed at local projects: from a project folder, a window pops up,
asks for the key without showing it, saves it in the vault, writes it into the env file
that project reads, remembers that link, and closes.

Who it is for: a developer with several projects who today copies keys by hand between
provider dashboards, Pushkey and env files. It is also the safe path the project's own
rules recommend for long-lived keys: typed locally into a hidden prompt, never through
chat or an LLM (AGENTS.md, "MCP Plaintext-over-Chat Policy").

## 2. What exists on the base commit

Each line carries its probe.

- `pushkey add NAME [VALUE] --project P [--file F] [--as VAR] [--yes]`: asks the value
  hidden when it is left out (`pushkey_cli.py:834`) and connects only when `--project` is
  given (`pushkey_cli.py:841`); without it the key goes to the vault only.
- The connect flow: preview, `Confirm? [y/N]`, extra confirmations, write
  (`_connect_flow`, `pushkey_cli.py:749-770`; `_confirm_connection`, `:700-730`). The
  preview line is `Save to {project} -> {environment} -> {file} as {var}`
  (`pushkey_connect.py:890`); the environment defaults to `dev` (`pushkey_connect.py:608`).
- `suggest()` (`pushkey_connect.py:1375`) proposes a project (current folder, last used,
  projects of the same provider), a file (the project's `default_file`; else `.env.local`
  when a Next.js or Vite config is in the folder; else `.env`) and variable names (from
  `.env.example` / `.env.sample`, only names matching the provider's patterns). The CLI
  never calls it (no `suggest(` in `pushkey_cli.py`).
- A folder matches a registered project only exactly (`_find_registered`,
  `pushkey_connect.py:198-210`): a subfolder of a project is "not registered".
- `register_project(path, name=)` (`pushkey_connect.py:228`) raises `project_exists` or
  `project_limit` (free tier: one project).
- Unlock: `PUSHKEY_MASTER` or a hidden `Master password: ` prompt (`_get_password`,
  `pushkey_cli.py:352-361`), or a scoped agent token from `--token` /
  `PUSHKEY_AGENT_TOKEN` (`:363-364`). `main()` unlocks before any command runs
  (`pushkey_cli.py:1356`). The project config is readable without the master password
  (its key comes from the salt file; add-and-connect spec, section 2).
- A key name already in the vault: `add` stops with
  `Error: 'NAME' already exists. Use 'rotate' to update.` (`pushkey_cli.py:828-830`).
  `connect` links an existing key (`cmd_connect`, `:1065`); `rotate` replaces the value
  and syncs every connected file (`cmd_rotate`, `:916-936`, calls `_commit_rotation`,
  `:814`, then `_after_value_change`, `:773`).
- Safety the core already enforces: no secrets into a git-tracked file
  (`file_tracked_by_git`), an extra confirm for a browser-bundled name such as
  `NEXT_PUBLIC_` (`pushkey_cli.py:695-696`), atomic writes inside the registered folder,
  `.gitignore` upkeep (`pushkey_projectfs.py`).
- No Windows registry code exists in the repo (grep `winreg`: none).
- Smart App Control is on for the owner's PC and refuses freshly built unsigned exes
  (AGENTS.md:61-66), so a menu entry must not depend on a new `pushkey-cli.exe`.
- CLI tests drive prompts by monkeypatching `getpass.getpass`, `builtins.input` and
  `_stdin_is_interactive` (`tests/test_cli.py:106-153`).

## 3. Goals, non-goals, anti-goals

Goals

- G1. Right-click a folder, or empty space inside an open folder, choose
  "Add key with Pushkey", and a console window opens for that folder.
- G2. The window finds the project: the registered project for that folder; else the
  nearest registered parent folder, after asking; else it offers to register the folder.
- G3. It lists the variable names the project expects (from `.env.example` /
  `.env.sample`) that its target env file does not have yet; pick one by number or type
  any name.
- G4. Hidden value, the existing preview line, confirm, then save and write through the
  PR #26 core with all its rules unchanged.
- G5. A key name already in the vault gets a choice instead of an error (5.3).
- G6. Each prompt has an idle limit (default 120 s). On timeout nothing is saved and the
  window closes.
- G7. After a save: `Closing in 5 s. Press any key to keep it open.` After an error or a
  cancel: the window stays open until a key press.
- G8. `pushkey menu install | remove | status` adds, removes and shows the menu entry,
  for the current Windows user only, no admin rights.

Non-goals

- Pushing to Vercel or any CI from the window (`sync_vercel` stays in the desktop app).
- Unlock options B (reuse the open app) and C (saved token) from the mock; option A only.
- A top-level entry in the Windows 11 short context menu (that needs a packaged app).
  The entry appears under "Show more options" / Shift+right-click on Windows 11
  (unchecked on this PC; verify at the first install).
- Menus for macOS or Linux file managers; a desktop-app toggle for the menu; a VS Code
  command (all later).
- Timed prompts outside Windows: `--popup` is a Windows feature; elsewhere `--here`
  works with the ordinary prompts.

Anti-goals (failure even if it works)

- The value in argv, the registry, a log line, the window title or the screen.
- A menu entry that launches something Smart App Control blocks.
- A window that closes on an error before it can be read.
- Writing anything the PR #26 core would refuse, or connecting to a parent project
  without asking.

## 4. Approaches

Unlocking the vault (mock board 3)

- A. Master password in the window each time. Works with the app closed; nothing new
  stored; can register folders. Costs one extra thing to type. **Picked** (my
  recommendation; the owner said "build it" on the mock that assumed A).
- B. Use the open, unlocked Pushkey app, falling back to the password. Needs a way for the
  window to prove itself to the app that is not designed yet.
- C. A saved agent token. No typing, but anything that can read the token can add keys,
  and it cannot register folders.

Launching the window

- Explorer menu entry in the current user's registry. **Picked**: one install, works in
  every folder, no file inside projects.
- A `.cmd` dropped into each project (the old helper's way): one file per project that
  can end up committed.
- A VS Code command: later; the extension exists, but the owner asked for a folder
  right-click.

Where the logic lives

- A `--here` mode of `pushkey add` that reuses `_connect_flow`, plus two small new
  modules (timed input, menu). **Picked**: one code path for terminal and window.
- A separate `pushkey-addkey` program: duplicates unlock, preview and error handling.

## 5. Design (approaches A, menu entry, `add --here`)

### 5.1 Command line

`pushkey add [NAME] [VALUE] --here [--folder PATH] [--popup] [--idle-timeout SECONDS]`

- `--here`: a plain flag: work for a folder instead of a named project. The folder is
  `--folder PATH`, else the current directory. (An option with an optional argument
  would swallow `NAME`; `pushkey add --here OPENAI_API_KEY` must read the name as a name.)
  Cannot be combined with `--project`. `NAME` is optional only with `--here`.
- `--here` needs the same scopes as `add --project` (write and inject): extend
  `_scopes_needed` (`pushkey_cli.py:504`) the same way. It is a command-line mode only;
  the interactive shell does not get it (non-goal).
- `--popup`: window behaviour for the menu: timed prompts (G6), the closing countdown and
  pause (G7). Windows only; elsewhere it prints one line and runs without timers.
- `--idle-timeout`: seconds per prompt, default 120 with `--popup`.
- The menu runs `add --here --popup --folder "<folder>"`, the folder last: Explorer passes
  a drive root as `D:\`, and `"D:\"` ends in an escaped quote; with the folder last only
  the folder argument is damaged and the CLI repairs it (a trailing `"` dropped, a bare
  `D:` read as `D:\`). The command line never holds a value.
- Under `--popup` one wrapper around the whole run, unlock included, catches
  `SystemExit` and unexpected exceptions so every exit path reaches the end-of-run step
  (5.2 step 10). `_connect_error_exit` and the wrong-password exit call `sys.exit`
  directly (`pushkey_cli.py:631`, `:465`), so the wrapper has to sit in `main()`.

### 5.2 Order of steps in the window

1. Header: `Folder   <folder>`.
2. Find the project, before unlocking (the config does not need the password):
   - the folder is registered: `Project  <name>`;
   - a parent folder is registered: `This is inside project <name>.` then
     `1  Save to <name> (<sub>/<file>)` / `2  Make <folder name> its own project`,
     default 1. Choice 1 keeps the parent project and writes the env file inside the
     subfolder (for example `web/.env.local`): env paths may have folders as long as the
     file name is `.env` or `.env.*` (`validate_env_relpath`, `pushkey_projectfs.py:103`).
     Choice 2 on the free tier ends in `project_limit` (step 4);
   - nothing registered: `This folder isn't a Pushkey project yet.` then
     `Register it as "<folder name>"? [Y/n]`; "n" cancels;
   - the store is not migrated yet (`migration_pending`): skip this step and do it after
     step 3. A master-password unlock is what migrates it (`_after_master_unlock` calls
     `ensure_migrated`, `pushkey_cli.py:440-451`), so refusing here would block the very
     first use on a store PR #26 has not migrated yet. An unreadable config: the error,
     then the pause.
3. Unlock: the existing master-password path, with the idle limit under `--popup`. Under
   `--popup` a wrong password asks again, at most three tries, then the pause (today the
   CLI exits at once, `pushkey_cli.py:463-465`; without `--popup` that stays).
   `PUSHKEY_MASTER` and agent tokens keep working as today; a token session that needs to
   register a folder gets the existing scope refusal and the pause.
4. Register now if step 2 chose to (after unlock). `project_limit` and `project_exists`
   are shown as errors, then the pause.
5. Target file: the first file `suggest()` gives for the folder the window works in: the
   project's `default_file` when it is not `.env`; else `.env.local` when a Next.js or
   Vite config is in that folder; else `.env` (`pushkey_connect.py:1431-1437`).
   `register_project` always stores `default_file: ".env"` (`pushkey_connect.py:250-255`),
   so `.env` counts as "not chosen", exactly as `suggest()` treats it. For choice 1 of a
   subfolder, the check runs in the subfolder and the result is prefixed with its path.
   The file is passed to the core explicitly.
6. Key name: `NAME` if given. Otherwise `Not filled in yet (from .env.example):` and a
   numbered list of names that are in `.env.example` / `.env.sample`, are not in the
   target file, and are not connected in this project; `Key name [1]:` takes a number or
   any name. With no template names: `Key name:`. The vault key is the name upper-cased
   (as `add` does today); the variable in the file is the name as written in the template.
7. The name is already in the vault: 5.3.
8. `Value for NAME (hidden):`, timed under `--popup`. Empty: error, pause.
9. `_connect_flow` as today: preview line, `Confirm? [y/N]`, extra confirmations
   (browser-bundled name, other environment), connect, result lines. Under `--popup` its
   questions use the timed prompt too.
10. End: success prints `Closing in 5 s. Press any key to keep it open.`; a key press
    switches to `Press any key to close.` An error or a cancel prints
    `Press any key to close.` A timeout prints `No input for N s. Nothing was saved.
    Closing.` and exits at once. Exit codes stay as today (0 on success).

### 5.3 Name already in the vault

```
OPENAI_API_KEY is already in the vault.
Used in  myapp-api  .env
  1  Connect the saved key here (no typing)
  2  Replace its value everywhere it's used, and connect it here
  3  Save a separate key for this project (asks for a vault name)
  4  Cancel
```

- 1: connect the existing key (the `cmd_connect` path, no value).
- 2: hidden new value, then ONE confirmation before anything changes: the connect
  preview for this project plus every file the replacement will rewrite (from the key's
  connections), ending `Replace and update these files? [y/N]`. Only after "y": the
  existing rotate path (`_commit_rotation` + `_after_value_change`), then the connect
  here (with the confirmations it already has already answered by this one, except the
  extra ones: browser-bundled name, other environment). A "no" or a timeout changes
  nothing.
- 3: asks `Vault name [OPENAI_API_KEY_MYAPP]:`, then the normal new-key flow with that
  vault name and the variable name unchanged (`--as`).
- 4: cancel, pause.

Choices 2 and 3 are my additions to the mock (the mock had connect / replace / cancel).

### 5.4 Timed hidden input (Windows)

A small module reads one line from the console key by key (`msvcrt.kbhit` / `getwch`,
the same calls `getpass` uses on Windows) with a deadline:

- hidden mode echoes nothing; visible mode echoes typed characters;
- Backspace edits, Enter ends, Ctrl+C cancels, pasted text arrives as keys;
- no key before the deadline returns "timed out"; the deadline restarts on each key;
- a test hook replaces the key source so tests feed keys and timeouts without a console.

Without `--popup` nothing changes: `getpass` and `input` as today.

### 5.5 Menu entry

`pushkey menu install` (Windows only; elsewhere: one line, usage exit code) writes, under
`HKEY_CURRENT_USER\Software\Classes`:

- `Directory\shell\PushkeyAddKey` (right-click a folder), command argument `"%1"`;
- `Directory\Background\shell\PushkeyAddKey` (right-click inside a folder), `"%V"`.

Each gets the text `Add key with Pushkey`, an `Icon`, and a `command` subkey whose
default value is the command line:

- run from source or pip: `"<python.exe>" "<absolute path of pushkey_cli.py>" add --here --popup --folder "%1"`;
- run as a frozen exe: `"<pushkey-cli.exe>" add --here --popup --folder "%1"`, with a
  warning that Smart App Control may block an unsigned exe.

(`%V` in place of `%1` for the `Background` key.)

`install` warns and stops when the script it would point at is inside a `.worktrees`
folder (a removed worktree breaks the menu); `install --force` installs anyway, for
testing a branch before it merges. `status` shows which checkout the menu points at. `menu remove` deletes both keys. `menu status` prints whether each
key exists and its command. Registry access goes through one small interface so tests use
an in-memory fake; one Windows-only test writes and deletes a throwaway key under
`HKCU\Software\PushkeyTests\<random>`, never under `Software\Classes`.

### 5.6 Safety rules

Everything in the add-and-connect spec, section 5.7, plus:

- the value is never echoed, never in argv, the registry, the window title or a log line;
- the menu command carries only the folder path, quoted;
- a timeout or cancel saves nothing; partially typed input is dropped;
- no new place stores the master password.
- registering a folder (a new project, or subfolder choice 2) needs a master-password unlock,
  as `pushkey project` does; under an agent token it is refused and nothing is saved (my call
  after the plan review: the unlock mock already said a token cannot register folders).

### 5.7 Tests (each written failing first)

- Project resolution: exact match, nearest registered parent, none, differently spelled
  paths on Windows.
- Name list: template names minus names in the target file minus names connected here;
  no template; a template that is a link (ignored, as `_env_names` does).
- Timed input with a fake key source: Enter, Backspace, Ctrl+C, timeout, hidden echo.
- The window flow end to end with fake keys and an isolated home: happy path writes the
  vault and the file; walk-away saves nothing; each 5.3 choice; unregistered folder is
  registered; a git-tracked file is not written and the window pauses; free-tier
  `project_limit`.
- Menu: fake registry gets both keys with the right quoting and `%1` / `%V`; remove
  deletes them; refusal outside Windows; refusal for a `.worktrees` path; the value never
  appears in a registry value (only the folder placeholder does).
- Builder's real check before hand-over, with a throwaway vault: a scratch home (set
  `USERPROFILE`; the vault lives at `Path.home() / ".pushkey"`, `pushkey_shared.py:9`) with
  its own master password and a scratch project; run the exact command line `menu
  install` writes, in a new console window, through the happy path and the walk-away
  case; screenshot the window and read the env file back. Then `menu install --force`
  into the real registry, check `menu status` and the keys with `reg query`, and leave it
  installed for the owner (`menu remove` undoes it).
- The owner's check: the Explorer right-click itself uses the real vault and the real
  master password, so only the owner can run it. Suggested: right-click an existing
  project, add a dummy key such as `PUSHKEY_TEST_KEY`, then delete it. "Done" is
  reported with this step marked as the owner's, not as verified by the builder.

## 6. Order of work

1. Timed input module (5.4).
2. Core helpers: nearest registered parent, names still to fill (in `pushkey_connect.py`).
3. `add --here` without `--popup` (5.1, 5.2, 5.3).
4. `--popup` behaviour (timers, countdown, pause).
5. `pushkey menu install | remove | status` (5.5).
6. `build_exe.py` hidden imports for the new modules; README, AGENTS.md command table,
   `web/public/llms.txt` command list.
7. The real check on this PC (5.7, last item).

PR #26 is not merged: this branch rebases when it merges.

## 7. Owner decisions

- Q1. Unlock option: A (taken from the approved mock; say if you want B or C later).

Calls made after the builder check (the designer's, for the owner to check while reading):

- `--here` is a flag and the folder comes from `--folder` (5.1), so `NAME` is never
  read as a folder.
- A store not migrated yet is resolved after unlock, because unlocking migrates it (5.2
  step 2).
- The target file follows `suggest()`, so a Next.js project gets `.env.local` even though
  registration stores `.env` (5.2 step 5).
- A subfolder of a project writes to the subfolder's own env file under the parent
  project (`web/.env.local`) (5.2 step 2).
- "Replace everywhere" asks once, listing every file it will rewrite, before anything
  changes (5.3).
- Under `--popup`, a wrong password gets three tries, and every exit path pauses (5.1,
  5.2 step 3).
- Installing the menu from a worktree needs `--force`; the Explorer right-click with the
  real vault is the owner's check (5.5, 5.7).

## 8. Left to the builder

Exact wording of messages, module and function names, the console window title, the icon
file the menu points to, and the layout of the numbered lists.
