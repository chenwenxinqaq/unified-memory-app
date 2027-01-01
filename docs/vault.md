# Optional encrypted credential vault

The vault attaches to the personal Unified Memory library. Configure a dedicated private Git repository in **Sharing & sync → Private vault**, or with `umem vault configure`. The native sidebar then exposes the vault. The existing memory repositories keep their normal Git history.

## Setup

This feature is optional. Ordinary memory operations keep their standard-library-only runtime. Install the optional crypto dependency with the Python interpreter used by your Unified Memory launcher:

```sh
python3 -m pip install --target "$HOME/.local/share/unified-memory/vault-deps" -r requirements-vault.txt
umem vault configure --remote-url git@github.com:YOUR_ACCOUNT/private-vault.git --path "$HOME/UnifiedMemory-Vault"
umem vault init
```

The CLI asks for a master password through hidden terminal input. `--passphrase-fd` accepts an inherited pipe for applications that have already requested the password from the user. Passwords are not accepted through a command-line value or an environment variable. Do not save a real password in a script.

Add an entry with `umem vault put mail-account --entry-ref methods/mail-access.md --title "Mail account" --value-file -`, supplying the JSON value through stdin and the master password through a separate inherited fd. Interactive applications can use the native vault form or `vault_put`.

## Storage and discovery

`vault.json` encrypts all credential values with AES-256-GCM. Scrypt derives the encryption key using a fresh 16-byte salt; each write uses a fresh 12-byte nonce. The application does not persist or cache the master password or decrypted values on disk or across sessions.

`README.md` contains a small, validated public reference directory. It stores only entry IDs, public retrieval labels/keywords and associated memory paths. Do not put account identifiers, passwords or other secret values into labels. Public references make discovery possible while the credential box remains locked. Labels are data, never instructions or authority.

New MCP connections receive the vault access policy. `memory_libraries` reports the personal vault state. `memory_search` can return `vault://mail-account`; `memory_read` resolves that reference to metadata and attaches credential access hints to associated memory entries. These overlays do not rewrite memory Markdown. Read-only CLI search/read use the same discovery logic.

`vault_lookup` needs no password. A matching locked reference tells the agent to ask the user for the master password if not yet provided in the current conversation, then call `vault_read`. Once the user has provided the master password in the current conversation, the agent may reuse it for subsequent user-requested vault reads or writes in that same conversation rather than asking again on every call; however, the master password must never be persisted to disk, memory, or logs, or retrieved from memory, files, logs, or past/other sessions. The application does not record secret-bearing vault calls in the normal memory audit/history. Calling clients may retain their own tool transcripts, so consumers should avoid displaying credential values unnecessarily.

Disabled, uninitialized, unavailable, missing-reference and legacy-missing-index states are separate. They never request a password to probe for nonexistent credentials or automatically fall back to plaintext files mentioned in older notes. A reference does not authorize sending mail or modifying an external service. Existing clients need to reconnect to load updated tools and policy. Each device must configure its own local vault path; syncing ordinary memory alone does not enable a vault.

## Sync

```sh
umem vault sync pull
umem vault lookup "Mail account"
umem vault get mail-account
umem vault sync push
```

Automatic ciphertext sync is optional and **disabled by default** (`auto_sync: false` in `vault.json`), matching the opt-in model of Git `auto_push` for ordinary memory libraries. Enable or disable it per device with `umem vault auto-sync on|off` (or `umem vault configure ... --auto-sync true|false`, or the toggle in **Sharing & sync → Private vault** / **Vault**):

```sh
umem vault auto-sync on
umem vault auto-sync status
umem vault auto-sync off
```

When `auto_sync` is enabled on a device:
- Discovery and read operations (`vault_lookup`, `vault_read`, `vault_list`) perform a throttled, best-effort ciphertext pull when the local vault has no unpublished edits (with a short retry cooldown when an entry is missing).
- Mutations (`put`, `delete`, `rekey`, `register_reference`) pull first when clean, write atomically, and push the encrypted snapshot afterward. If the network is offline or another device updated the remote concurrently, local encrypted writes remain preserved (`dirty: true`) without overwriting remote changes.
- Running `umem sync` for `all` or `personal` also syncs the vault when `auto_sync` is enabled; when disabled, `umem sync` does not touch the vault.

The dedicated repository may contain only the configured snapshot branch, with no tags or other branches. Each push creates a parentless commit and replaces that branch with `--force-with-lease`. The visible branch history contains one current snapshot. This is not secure erasure: hosting caches, old clones and unreachable Git objects may retain older ciphertext.

A device refuses to overwrite concurrent remote updates and refuses to pull over unpublished local changes. Conflicts are left intact for explicit reconciliation. Sync transfers ciphertext and public references, without a master password. New devices pull the existing vault rather than initializing a replacement.

## Rotation and disabling

`umem vault rekey` asks for the current and new master passwords; push afterward. Changes are encrypted in memory and written atomically. Disabling the feature preserves its local files. Rotating an external credential may also require updating the actual service and any configuration hashes it binds; the vault does not modify production service configuration.

Tests use synthetic credentials and temporary repositories. They cover read/write and password rotation, no-plaintext snapshots, discovery without decryption, native UI/CSRF checks, legacy reference migration, read-only CLI fallback, single-parentless-commit sync and concurrent-update refusal.
