<div align="center">

<img src="docs/banner.png" alt="Pushkey, Encrypted API key manager for developers" width="100%" />

<br/>

[![Version](https://img.shields.io/badge/version-2.1.0-00d9ff?style=for-the-badge&logo=github)](https://github.com/Push-Key/pushkey/releases)
[![npm](https://img.shields.io/badge/npm-%40pushkey%2Fcli-cb3837?style=for-the-badge&logo=npm&logoColor=white)](https://www.npmjs.com/package/@pushkey/cli)
[![License](https://img.shields.io/badge/license-MIT-7c3aed?style=for-the-badge)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12%20verified-3572A5?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![Tests](https://img.shields.io/badge/tests-334%20passed%20%7C%201%20skipped-22c55e?style=for-the-badge&logo=pytest&logoColor=white)](tests/)
[![Platform](https://img.shields.io/badge/platform-win%20%7C%20mac%20%7C%20linux-64748b?style=for-the-badge)](#installation)

<br/>

> [!WARNING]
> Pushkey is in pre-production hardening. The local security baseline is verified,
> but cloud durability, complete administrator authorization, release signing,
> and production operations remain open roadmap gates.

> Pushkey stores, rotates, and injects your API keys using **AES-256-GCM** encryption with **Argon2id** key derivation ,
> the same primitives used in password managers you already trust.
> The vault never writes plaintext to disk.
> The encrypted backup beta stores ciphertext only: even we can't read your keys.

<br/>

[**⚡ Quick Start**](#-quick-start) · [**💻 CLI**](#-cli-reference) · [**🔐 Crypto**](#-vault-format--crypto) · [**✨ Features**](#-features) · [**🤝 Contribute**](#-contributing)

</div>

---

## 🤔 Why Pushkey

Most developers manage API keys in `.env` files, shell profiles, or their brain. That means:

| 😬 The problem | ✅ Pushkey fixes it |
|----------------|---------------------|
| Keys committed to git by accident | Every connected file is listed in `.gitignore` before it is written, and a file git already tracks is refused |
| Keys shared over Slack in plaintext | Encrypted vault, share the vault, not the secret |
| No idea when `sk-abc123` was last rotated | Per-key rotation timestamps + health scoring |
| One key used across 6 projects | Connect one key to many projects, each with its own file and variable name |
| No audit trail | Encrypted per-entry audit log with deterministic replay |

---

## ⚡ Quick Start

### Install

**via npm** *(recommended, works everywhere Node is installed)*
```bash
npm install -g @pushkey/cli
```

**via pip**
```bash
pip install pushkey
```

**via npx** *(no install needed)*
```bash
npx @pushkey/cli --help
```

**from source**
```bash
git clone https://github.com/Push-Key/pushkey.git
cd pushkey
pip install -r requirements.txt
```

### First run

```bash
# 1. Initialize your vault
pushkey init
# → Sets master password, generates PUSH-XXXX-XXXX-XXXX-XXXX recovery code (save it!)

# 2. Register a project folder, then add a key and connect it to that project
pushkey project add ~/my-project
pushkey add OPENAI_API_KEY --project ~/my-project
# → Prompts for the value (hidden), shows what will be written, then writes it
#   to the project's .env and lists .env in the project's .gitignore first.
#   Add --file .env.local and --as NEXT_PUBLIC_KEY to choose the file and variable name.

# 3. Update the connected files later (for example after a rotation)
pushkey sync
# → Rewrites only the variables Pushkey manages; the rest of the file is left alone.
#   Before changing a file it copies the old one to ~/.pushkey/env-backups/ (newest 3 per file).

# 4. Or launch the GUI
python pushkey.py
```

> [!NOTE]
> A value typed on the command line (`pushkey add NAME value`) stays in your shell history. Leave the value off and Pushkey asks for it with a hidden prompt.

> [!TIP]
> Set `PUSHKEY_MASTER` in your shell profile to skip the password prompt in scripts. Use a separate service account password, never your personal master password.

### Add a key from a folder

```bash
# Work out the project for a folder, then add a key to it (current folder unless --folder)
pushkey add --here [--folder PATH]
# → Finds the registered project the folder belongs to (or offers to register it), lists names
#   from .env.example that are not filled in yet, asks for the value (hidden), shows exactly what
#   it will write, and saves only after you confirm.

# Windows only: put "Add key with Pushkey" in File Explorer's folder right-click menu
pushkey menu install
pushkey menu status
pushkey menu remove
```

Right-click a project folder (or empty space inside it) and choose **Add key with Pushkey**. On Windows 11 it is under **Show more options**. A console window opens and asks for the master password every time. The value is typed hidden and never goes on the command line; the menu command carries only the folder path. The window closes after 5 s on success, waits for a key press on an error, and gives up with nothing saved after 2 minutes without typing.

> [!NOTE]
> `pushkey menu install` stops when run from a `.worktrees` checkout, because removing that checkout would break the menu. Add `--force` to install anyway. `pushkey menu` does not unlock the vault, and it is Windows only.

> [!NOTE]
> Registering a new folder needs the master password. An agent token cannot register new folders.

### Upgrading from an earlier version

The first time you unlock with your master password (desktop app or CLI), Pushkey makes a one-time move: the desktop app's named projects become entries in the shared project list (keyed by folder path, used by the desktop, CLI, web app and MCP server), and every key-to-project assignment becomes an explicit connection to `.env` with the key's name as the variable. The old entries stay in `config.json` under `projects_legacy`, running it twice changes nothing, and projects over your plan limit are not removed. A one-time notice in the desktop and web app lists anything that could not be moved; `pushkey project dismiss-notice` hides it.

---

## 💻 CLI Reference

```
┌─────────────────────────────────────────────────────────────────┐
│  PUSHKEY CLI                                                     │
├────────────┬────────────────────┬───────────────────────────────┤
│  add       │ <NAME> [VALUE]     │ Store a key (--project to     │
│            │                    │ connect it at the same time)  │
│  add --here│ [--folder PATH]    │ Add a key from a folder       │
│  menu      │ <action>           │ Explorer menu entry: install, │
│            │                    │ remove, status (Windows only) │
│  connect   │ <NAME> --project P │ Connect a key to a project    │
│            │                    │ file (--file, --as)           │
│  where     │ <NAME>             │ Where a key is connected and  │
│            │                    │ whether each file is current  │
│  sync      │ [NAME] [--project] │ Rewrite connected files       │
│  project   │ add|remove|list    │ Register project folders      │
│  get       │ <NAME>             │ Print or copy (--clip)        │
│  list      │                    │ All keys + health status      │
│  rotate    │ <NAME> [VALUE]     │ Rotate to new value           │
│  delete    │ <NAME>             │ Remove a key                  │
│  status    │                    │ Vault health summary          │
│  inject    │ [--project P]      │ Write a project's connected   │
│            │                    │ keys (--all: connect all)     │
│  import    │ <FILE>             │ Bulk import from .env file    │
│  info      │ <NAME>             │ Full key metadata             │
│  history   │ <NAME>             │ Rotation history (--reveal)   │
│  log       │                    │ Audit log (--limit N)         │
│  passwd    │                    │ Change master password        │
│  init      │                    │ First-time vault setup        │
│  completion│ <bash|zsh|ps>      │ Shell completion script       │
└────────────┴────────────────────┴───────────────────────────────┘
```

**Common patterns:**

```bash
# 🏷️  Add a key, provider auto-detected from name/prefix
pushkey add STRIPE_SECRET_KEY sk_live_...

# 📋  Copy to clipboard without printing to terminal
pushkey get OPENAI_API_KEY --clip

# 🔗  Connect a key you already have to a project file and variable
pushkey connect STRIPE_SECRET_KEY --project ~/shop --file .env.local --as STRIPE_KEY
# A key whose environment differs from the project's asks for an extra confirmation
# (--confirm env_mismatch), and so does a secret key written to a variable that gets
# bundled into browser code, such as NEXT_PUBLIC_... (--confirm public_prefix)

# 🔎  See where a key is used and whether each file is up to date
pushkey where STRIPE_SECRET_KEY

# 📥  Bulk import from an existing .env backup
pushkey import .env.backup

# 🐚  Add shell completion (bash example)
pushkey completion bash >> ~/.bashrc
```

---

## 🔐 Vault Format & Crypto

> 🔍 This section exists for the security community to audit. All crypto lives in [`pushkey_crypto.py`](pushkey_crypto.py).
> Full binary spec: [SECURITY.md](SECURITY.md)

### V3 Vault Layout

```
 ╔══════════════════════════════════════════════════════════╗
 ║  🪄  Magic       PK3\x00          4 bytes                ║
 ╠══════════════════════════════════════════════════════════╣
 ║  🧂  pw_salt     random           32 bytes  ─┐           ║
 ║  🧂  rec_salt    random           32 bytes   │ KDF inputs ║
 ╠══════════════════════════════════════════════════════════╣
 ║  🔑  pw_nonce    random           12 bytes  ─┐           ║
 ║      pw_ct       AES-GCM(vault_key, pw_key) 48 bytes  ─┘ ║
 ╠══════════════════════════════════════════════════════════╣
 ║  🆘  rec_nonce   random           12 bytes  ─┐           ║
 ║      rec_ct      AES-GCM(vault_key,rec_key) 48 bytes  ─┘ ║
 ╠══════════════════════════════════════════════════════════╣
 ║  📦  body_nonce  random           12 bytes  ─┐           ║
 ║      body_ct     AES-GCM(vault_key, JSON)  variable  ─┘  ║
 ╚══════════════════════════════════════════════════════════╝
```

**Two independent unlock paths, neither has access to the other's salt:**

```
🔑 Master password  →  Argon2id(pw, pw_salt)   →  vault_key  →  decrypt body
🆘 Recovery code    →  Argon2id(code, rec_salt) →  vault_key  →  decrypt body
```

The `vault_key` is a random 256-bit key created at vault init and never written to disk in plaintext. Changing your master password re-encrypts only the password slot, the recovery slot and vault body are untouched.

### Key Derivation

```python
# ✅ Argon2id, memory-hard, GPU-resistant (preferred)
Argon2id(secret=password, salt=salt, time=3, memory=64MB, parallelism=4, hash_len=32)

# ⬇️  PBKDF2-SHA256 fallback (if argon2-cffi not installed)
PBKDF2(password, salt, iterations=600_000)
```

### Vault Version History

| Version | Magic | Cipher | KDF | 🆘 Recovery |
|---------|-------|--------|-----|:-----------:|
| **V3** *(current)* | `PK3\x00` | AES-256-GCM | Argon2id | ✅ |
| V2 *(legacy)* | `PK2\x00` | AES-256-GCM | Argon2id | ❌ |
| V1 *(legacy)* | *(none)* | Fernet/AES-128-CBC | PBKDF2 | ❌ |

V2 and V1 vaults are auto-detected and migrated on first open, no action needed.

> [!IMPORTANT]
> The recovery code (`PUSH-XXXX-XXXX-XXXX-XXXX`) is shown **exactly once** at vault creation. Pushkey never stores it, not on disk, not in the cloud. Treat it like a seed phrase.

---

## ✨ Features

<table>
<tr>
<td width="50%">

**🔒 Encryption**
- AES-256-GCM vault, any tamper invalidates the MAC
- Argon2id KDF, 64 MB memory cost, GPU-resistant
- Independent recovery key slot (80-bit entropy)
- Atomic writes via `os.replace()`, no partial vault states
- Rolling backups (last 3 kept automatically)

**🔄 Key Management**
- Rotation tracking with full history per key
- Health scoring: 🟢 fresh / 🟡 aging / 🔴 critical
- Auto-tags 32+ providers by key name/prefix
- Env tiers: `dev` · `staging` · `prod` · `all`
- Bulk import from `.env` files

</td>
<td width="50%">

**💉 `.env` Injection**
- Lists the file in the project's `.gitignore` before writing it, and refuses a file git tracks
- Per-key connections: project, file and variable, with a preview before every write
- Environment is a label and a warning (a prod key into a dev project asks first), never a silent filter
- Drop zone for batch imports

**🖥️ Interface**
- Desktop GUI, dark/light themes, neon stat cards
- CLI with shell completion (bash/zsh/PowerShell)
- VS Code extension, health decorations in editor
- Chrome/Edge extension, live status in browser

**🔐 Auth & Sync**
- TOTP MFA (Google Authenticator compatible)
- FIDO2/YubiKey (Enterprise)
- Encrypted cloud backup beta
- CI/CD export workflow planned after alpha

</td>
</tr>
</table>

---

## 💼 Tier Comparison

<div align="center">

| Feature | 🆓 Free | 🚀 Starter | ⚡ Pro | 👥 Team | 🏛️ Enterprise |
|---------|:-------:|:----------:|:------:|:-------:|:-------------:|
| Keys | 15 | 50 | ∞ | ∞ | ∞ |
| Projects | 1 | 3 | ∞ | ∞ | ∞ |
| Devices | 1 | 1 | 3 | 5 | ∞ |
| ☁️ Encrypted backup beta | ❌ | ✅ | ✅ | ✅ | ✅ |
| ⚡ CI/CD export workflow | ❌ | ❌ | Planned | Planned | Planned |
| 🕵️ Git scan | ❌ | ✅ | ✅ | ✅ | ✅ |
| 👥 Team RBAC | ❌ | ❌ | ❌ | ✅ | ✅ |
| 🔐 TOTP MFA | ✅ | ✅ | ✅ | ✅ | ✅ |
| 🗝️ YubiKey MFA | ❌ | ❌ | ❌ | ❌ | ✅ |
| 🏛️ SSO (SAML/Okta) | ❌ | ❌ | ❌ | ❌ | ✅ |
| ⚙️ Dynamic secrets | ❌ | ❌ | ❌ | ❌ | ✅ |

</div>

<div align="center">

**[→ Get a license at pushkey.dev](https://pushkey.dev)**

</div>

---

## 🛡️ Security Controls

| Control | 🟢 What it does |
|---------|----------------|
| 🔑 **Master password** | Never stored, vault is cryptographically useless without it |
| 🔀 **Vault key isolation** | Random 256-bit key encrypts the body; password/recovery code never touch data directly |
| ✍️ **Atomic writes** | `.tmp` → `os.replace()`, no partial vault states possible |
| 🔒 **File permissions** | `vault.enc` and `.salt` set to `chmod 600` on write |
| 💾 **Rolling backups** | Last 3 vault snapshots at `~/.pushkey/vault_backup_*.enc` |
| 📵 **No plaintext on disk** | Vault, config, and audit log all encrypted at rest. Project env files and the env-file backups below are plaintext by nature |
| 🗂️ **Env file backups** | Before Pushkey changes a project env file it copies the old one to `~/.pushkey/env-backups/<project id>/` (newest 3 per file; folder `0700`, files `0600` on POSIX). These copies are plaintext, kept outside the project so they cannot be committed |
| 🙈 **`.gitignore` guard** | Connecting or syncing a file lists that exact file in the project's `.gitignore` before writing, and refuses a file git already tracks |
| 🌐 **Zero-knowledge cloud** | Server stores only ciphertext, no key material ever transmitted |

> [!WARNING]
> If you lose both your master password **and** your recovery code, your vault **cannot be recovered by anyone, including us**. Store your recovery code offline: paper copy, separate password manager, or safety deposit box.

---

## 🏗️ Architecture

```
~/.pushkey/
├── 🔐 vault.enc          AES-256-GCM encrypted vault (V3)
├── 🧂 .salt              32-byte random salt  (chmod 600)
├── ⚙️  config.json        AES-256-GCM encrypted config: the registered projects, keyed by folder path
├── 🗂️  env-backups/       Plaintext copies of replaced env files (newest 3 each)
├── 📋 pushkey.log        Encrypted binary audit log
├── 📡 health.json        Public sidecar, health + timestamps, no secrets
├── 🪪 .license           AES-GCM encrypted tier token
├── 📲 .mfa               Encrypted TOTP secret
├── 🗝️  .fido2             FIDO2 credential blob
└── 📥 import/            Drop zone for bulk .env imports

pushkey/
├── 🖥️  pushkey.py         Desktop GUI (CustomTkinter)
├── 💻 pushkey_cli.py     Standalone CLI                   ← open core
├── 🔒 pushkey_crypto.py  Crypto primitives, KDF, log      ← open core
├── 🗄️  pushkey_vault.py   Vault I/O (load/save/config)     ← open core
├── 📌 pushkey_shared.py  Path constants, tier schema      ← open core
├── 🏷️  pushkey_providers.py Provider detection (32+)       ← open core
├── 📦 providers.json     Provider pattern registry        ← open core
├── 🎨 pushkey_icons.py   27 Lucide-style PIL icons
├── 🪪 pushkey_tiers.py   License gates + heartbeat        [proprietary]
├── ☁️  pushkey_cloud_api.py FastAPI zero-knowledge backend [proprietary]
├── 🔧 vscode-pushkey/    VS Code extension
├── 🌐 browser-pushkey/   Chrome/Edge MV3 extension
└── 🖥️  web/               Next.js admin dashboard          [proprietary]
```

---

## 🧪 Tests

```bash
# 🧪 Run all 335 collected tests
pytest

# 🔍 Single module with verbose output
pytest tests/test_vault_crypto.py -v

# 📊 With coverage report
pytest --cov=. --cov-report=term-missing
```

| 📁 Test File | 🎯 Coverage |
|-------------|------------|
| `test_vault_crypto.py` | Vault round-trip, V2/V3/legacy formats |
| `test_encryption_edge_cases.py` | Edge-case values, special characters |
| `test_key_rotation.py` | Rotation timestamps and history |
| `test_env_injection.py` | `.env` merge, gitignore dedup |
| `test_multi_project.py` | Project link/unlink |
| `test_connect_core.py`, `test_connect_flow.py`, `test_connect_migrate.py` | Add-and-connect core: registry, preview, connect, sync, migration |
| `test_cli_connect.py`, `test_local_api_connect.py`, `test_mcp_connect.py` | Add-and-connect in the CLI, local API and MCP server |
| `test_desktop_projects.py`, `test_desktop_save.py` | Desktop add-and-connect screens and save safety |
| `test_env_text.py`, `test_env_backups.py`, `test_projectfs.py`, `test_config_storage.py` | Env text, backups, safe project writes, config storage |
| `test_provider_detection.py` | Provider pattern matching |
| `test_providers.py` | `pushkey_providers` module, 20 tests |
| `test_cli.py` | CLI commands, 26 tests |
| `test_tiers.py` | License, tier gates, heartbeat, 23 tests |
| `test_ui_helpers.py` | `_log_line_age_days` |

The 2026-07-20 Windows baseline collected 335 tests: 334 passed and one
symlink test was skipped because symlink creation was unavailable. See
[`docs/BASELINE_VERIFICATION_2026-07-20.md`](docs/BASELINE_VERIFICATION_2026-07-20.md).

---

## 🔓 Open-Core Model

Pushkey is **open-core**, the security-critical layer is fully open so you can audit exactly what protects your keys. The monetization layer is proprietary.

| Component | Open Source | Why |
|-----------|:-----------:|-----|
| `pushkey_crypto.py`, AES-256-GCM, Argon2id | ✅ | Audit the thing protecting your secrets |
| `pushkey_vault.py`, vault I/O | ✅ | Verify no plaintext ever touches disk |
| `pushkey_cli.py`, full CLI | ✅ | Free forever, no feature limits |
| `pushkey_providers.py`, 32+ providers | ✅ | Community can add new providers |
| `providers.json`, pattern registry | ✅ | Community contributions welcome |
| Desktop GUI | ❌ | Free tier (15 keys) → paid for full access |
| Encrypted backup beta | ❌ | Starter+ |
| CI/CD push, Team RBAC, SSO | ❌ | Pro / Team / Enterprise |

The CLI has **no key limit** and **no feature gates**. The GUI is where the tier system lives.

---

## 🧠 How the Crypto Works

> Skip this if you just want to use Pushkey. Read this if you want to understand why it's safe to trust it with production secrets.

### The core insight

Most "encrypted" tools encrypt the data directly with a password-derived key. This means:
- Changing your password requires re-encrypting all data
- There's no way to add a second unlock path (recovery key) without a completely different design

Pushkey uses **envelope encryption**, the same pattern AWS KMS, Age, and 1Password use:

```
Password  ──→  Argon2id  ──→  pw_key  ──→  encrypts ──→  vault_key (256-bit random)
                                                               │
Recovery  ──→  Argon2id  ──→  rec_key ──→  encrypts ──→  vault_key (same key)
                                                               │
                                                         encrypts body
                                                               │
                                                          vault JSON
```

The `vault_key` is random, generated once, never written to disk in plaintext. Both the password slot and the recovery slot are just two different encrypted copies of the same `vault_key`. This means:

- **Changing your password** → re-encrypt one 32-byte slot. Body untouched.
- **Adding a recovery key** → encrypt one extra 32-byte slot. Nothing else changes.
- **Compromising one slot** → doesn't reveal the other slot (independent salts, independent Argon2id invocations)

### Why Argon2id

Argon2id won the Password Hashing Competition (2015). It's memory-hard, cracking requires both CPU time AND RAM, which makes GPU/ASIC attacks expensive:

```
time_cost   = 3      iterations
memory_cost = 65536  KB = 64 MB per attempt
parallelism = 4      threads

→ ~300ms on a modern laptop per attempt
→ A GPU farm that does 1B SHA256/sec does ~15K Argon2id/sec at these settings
→ 8-char random password: ~200 years to crack at scale
```

---

## 🤝 Contributing

Pull requests welcome on the open-core surface. The highest-impact areas:

- 🏷️ **New providers** in `providers.json`, add a pattern entry and a matching test
- 🔍 **Security review** of `pushkey_crypto.py`, open an issue for any findings (see [SECURITY.md](SECURITY.md))
- 💻 **CLI improvements**, new commands, better error messages, cross-platform fixes
- 🐚 **Shell completions**, bash/zsh/PowerShell coverage improvements

```bash
git clone https://github.com/ebothegreat/pushkey.git
cd pushkey
pip install -r requirements-dev.txt
pytest   # ✅ confirm everything passes before opening a PR
```

> [!NOTE]
> PRs touching `pushkey_tiers.py`, `pushkey_cloud_api.py`, or `web/` are outside the open-core contribution surface and will be closed.

---

## 📄 License

MIT © [Pushkey](https://pushkey.dev), see [LICENSE](LICENSE)

🔍 Full vault format specification and responsible disclosure: [SECURITY.md](SECURITY.md)
