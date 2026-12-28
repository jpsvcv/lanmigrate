# Security model

LanMigrate is a LAN tool for moving files between two workstations you control. Its security model is intentionally simple: **a trusted local network, one random bearer token, optional native TLS with certificate pinning, integrity checks on every byte, and a hard separation between ordinary migration files and secrets.** This document describes what is protected, what is not, and how to use the tool without creating new risks.

## Trust boundary

```text
   Trusted LAN segment (you control both ends)
   ┌───────────────────────────────┐        ┌───────────────────────────────┐
   │ Source workstation            │ HTTP(S)│ Destination workstation       │
   │  - catalog + files            │◄──────►│  - client config (url, token, │
   │  - config.json (token)        │  LAN   │    optional CA pin)           │
   │  - request queue              │        │  - verified downloads         │
   │  - inbox (client uploads)     │        │  - uploads to server inbox    │
   │  - encrypted secrets archive  │        │  - watch state                │
   └───────────────────────────────┘        └───────────────────────────────┘
             │                                          │
             └──── 7-Zip AES-256 bundle + passphrase exchanged out of band ────┘
```

**In scope of the protection**

- Unauthorized devices on the same network cannot list the catalog, download files, use the inbox or read requests without the token.
- Accidental corruption or truncation in transit is detected by size and SHA-256 (downloads, inbox uploads with `X-Checksum-Sha256`, and recovery operations).
- A destination cannot ask the server for arbitrary filesystem paths, and an upload cannot escape `<data>/inbox/`.
- Credential-like files are blocked from the catalog by default.
- Secrets can be moved encrypted, with headers encrypted too, as a single archive.
- With native TLS enabled and the CA pinned on the client, the token, catalog, requests, uploads and file contents are encrypted and the server is authenticated on the wire.

**Out of scope**

- An attacker who can observe LAN traffic **when plain HTTP is used** (the default without certificates): the token and files can be read on-path.
- An attacker who can modify traffic in both directions when plain HTTP is used (no transport integrity or server authentication).
- An attacker who has stolen the **token** (TLS authenticates the server, not the client): anyone with the token can read the catalog, download files, create requests, reply and upload to the inbox. Tokens are bearer credentials; rotate them if exposed.
- A compromised endpoint (malware on the source or destination can read the files and token directly).
- Internet-facing deployment, multi-tenant access control or per-user permissions.
- A user who runs the server without TLS on an untrusted network. When the network is not fully trusted, use native TLS with a pinned CA (recommended), a VPN, or a dedicated VLAN.

TLS is optional in 1.1.0 (`server init --tls-cert ... --tls-key ...` or `certs create`); plain HTTP remains the zero-setup default for a trusted LAN. Behind a TLS reverse proxy the client still accepts `https://` URLs in connection codes, and `client configure --ca` pins the proxy's CA.

## Assets

| Asset | Where it lives | Protection |
|---|---|---|
| Curated migration files | Anywhere readable by the source user (referenced) or `<data>/files/` (`--copy`) | Bearer token; sensitive-name guard at publish time; TLS optional |
| Inbox uploads | `<data>/inbox/` | Token-protected PUT; safe single-filename validation; 1 GiB limit; optional `X-Checksum-Sha256`; never auto-added to the catalog |
| Access token | `<data>/config.json` (source); client config (destination) | File permissions (0600 best effort), never logged; also the input to `bundle` key derivation (not printed) |
| TLS private keys and local CA key | Directory chosen with `certs create --out` (for example outside the repository) | 0600 best effort; share only `ca.crt` with the destination; never commit or transfer keys with the catalog |
| Connection code (`LMG1-...`) | Terminal output; pasted into `configure` or an env var | Treated as a password; shared only over a trusted channel |
| Request/reply messages | `<data>/requests/*.json` | Token-protected API; 16 KiB limit; never include secrets |
| Encrypted secrets archive | Catalog resource + destination download | 7-Zip AES-256 with encrypted headers; passphrase out of band (manual or token-derived `bundle`) |
| Server log | `<data>/log/server.log` | Local file; contains client address, method, path and status only |
| Client config / watch state | Destination config directory | Outside the repository; ignored by `.gitignore` if copied into a checkout |

## Threat analysis

| Threat | Mitigation | Residual risk |
|---|---|---|
| Unauthorized client lists catalog or downloads files | Random 24-byte URL-safe token required on every `/api/*` call; constant-time comparison; 401 closes the connection | Token leakage via shell history, screen sharing, chat or logs |
| Token guessed or brute-forced | ~192 bits of entropy; no rate limiting needed in practice | — |
| Path traversal via resource or request IDs | IDs are matched against catalog entries or strict regexes; filenames are sanitised (`safe_filename`); download path comes from catalog/`files/` only | A catalog entry itself can reference any local file the operator added |
| Header injection through filenames | Filenames are reduced to a basename, control characters are replaced, header values are ASCII-escaped and percent-encoded | — |
| Accidental exposure of credentials | `server add` refuses names matching `SENSITIVE_NAME_RE` (`id_rsa`, `.ssh`, `.env`, `Login Data`, `Cookies`, `token`, `secret`, `*.kdbx`, `*.pem`, …) unless `--allow-sensitive` is passed | Guard is regex-based: false negatives are possible (e.g. innocuous filenames); review before adding |
| Secrets in transit readable on LAN | Optional native TLS 1.2+ encrypts the whole session (token, metadata, files, requests, uploads); encrypt secrets at rest with an AES-256 archive as well | Without TLS (default) HTTP is plaintext: use native TLS, a VPN or an isolated VLAN on untrusted networks; archive contents stay AES-256 either way |
| Eavesdropping on ordinary files | Plain HTTP by default; native TLS with CA pinning when enabled | Without TLS, anyone on-path can read file contents |
| On-path modification of downloads | Client verifies size + SHA-256 from metadata; with TLS and a pinned CA the channel and server certificate are authenticated | Without TLS a simultaneous on-path attacker controlling both metadata and bytes is out of scope |
| Rogue server on the LAN (wrong certificate) | Native TLS verifies hostname/IP SAN and chain; `client configure --ca` pins one local CA, so a server presenting another CA or a self-signed certificate is rejected | The destination must obtain the correct `ca.crt` (and its SHA-256 fingerprint printed by `certs create`) over a trusted channel |
| TLS private key or CA key disclosure | Keys stay on the source/CA host with 0600 best effort; only `ca.crt` and `server-fullchain.crt`/`server.crt` are shared; `certs create` refuses to overwrite existing files without `--force` | A stolen server key allows impersonation to clients that trust the CA; regenerate the CA and certificates |
| Inbox upload abuse (path traversal, overwrite, disk fill, malicious content) | Safe single-filename validation (400), token required (401), 1 GiB upload cap (413), hidden temp file + atomic rename, `409` on existing file without `overwrite=1`, optional SHA-256 header; files are not auto-cataloged | A token holder can still consume disk space up to the limit per file and store arbitrary content in `<data>/inbox/`; review before use and delete what you do not need |
| Silent corruption during upload | Client sends `X-Checksum-Sha256` and verifies the size/SHA-256 echoed in the server response; the server verifies before promotion when the header is present | A custom client that omits `X-Checksum-Sha256` gets no server-side checksum check (size is still enforced) |
| Oversized or malformed request bodies | 64 KiB JSON body limit (413, connection closed); upload limit 1 GiB (413, connection closed); JSON object required; messages/replies limited to 16 KiB | Memory use per connection is bounded; many concurrent connections are not rate-limited |
| Stored/reflected XSS via messages | API serves JSON only with `nosniff`; no HTML rendering anywhere | Third-party tools reading the API must escape text |
| Social engineering through request messages ("run this command") | Documentation and tooling treat messages as data; the tool executes nothing; agent workflow requires human approval for actions | Operator discipline |
| Log leakage | Server log records address, method, path and status; not tokens, bodies or replies | Request IDs appear in paths (harmless) |
| Token rotation not automatic | Manual: delete `config.json`, re-run `server init`, redistribute codes | Old codes stop working with 401 |
| Discovery leaks presence | Reply contains only service, version, HTTP(S) port and a TLS flag; can be disabled with `--no-discovery` | LAN peers can still see the TCP port is open |
| Recovery utility overwriting files or escaping the destination | `lanmigrate recover` never overwrites existing files (conflicts reported), validates relative paths, rejects `..`/drive/colon/NUL/absolute paths and symlink/junction ancestors, writes via a unique temp file and verifies SHA-256 after rename | A destination directory that is itself inside an attacker-writable tree is outside the model; review the report |
| Downloads overwrite important files | Existing destination file with different content is refused unless `--force`; verified identical file is left untouched | `--force` is explicit and deliberate |
| Malware scanning / EDR interference | Not addressed; large hashing/streaming may trigger scans | Performance impact |

## Token handling

- The token is created with `secrets.token_urlsafe(24)` on first `server init` (or first `serve`/`add`) and stored in `<data>/config.json`.
- The CLI never prints the raw token in normal output. `server connection` prints a code that **contains** the token and writes a warning to stderr.
- `client configure` does not echo the code or token; it saves the configuration after a successful ping (unless `--no-test`).
- Prefer `LANMIGRATE_CODE` over `--code` to keep the code out of shell history:

  ```powershell
  $env:LANMIGRATE_CODE = "LMG1-..."
  python -m lanmigrate client configure
  Remove-Item Env:\LANMIGRATE_CODE
  ```

- Client configuration is written atomically with best-effort `0600` permissions (`%LOCALAPPDATA%\LanMigrate\client.json` on Windows). Protect it like any credential file.
- **Rotation:** stop the server, delete `<data>/config.json`, run `server init --data <data> [--port N]` and generate new connection codes. The catalog and requests remain.

## Sensitive-name guard

`server add` checks every path component against `SENSITIVE_NAME_RE` (case-insensitive) in `lanmigrate/common.py`:

- directories and files such as `.ssh`, `.aws`, `.kube`, `.docker`, `.env` / `.env.*`;
- keys and certificates: `id_rsa*`, `id_ed25519*`, `id_ecdsa*`, `id_dsa*`, `*.pem`, `*.pfx`, `*.p12`, `*.key`, `*.kdbx`, `key4.db`, `private_key`, `private-key`;
- application credentials and profiles: `.git-credentials`, `.netrc`, `oauth_creds`, `auth.json`, `service.json`, `hosts.yml`, `confCons.xml`, `sitemanager.xml`, `recentservers.xml`, `Login Data`, `Cookies`, `Web Data`, `Local State`, `logins.json`;
- names containing `token`, `secret`, `password`, `passwd` or `credential`.

Two things to understand:

1. **It is a safety net, not a DLP product.** A file named `notes.zip` full of keys passes the guard. Deciding what belongs in the catalog is the operator's responsibility.
2. **Override deliberately.** `--allow-sensitive` exists for cases where the filename is misleading and you accept the risk. Prefer an encrypted archive instead.

## Encrypted secret bundles (recommended pattern)

Use [7-Zip](https://www.7-zip.org/) with AES-256 and header encryption:

```powershell
7z a -t7z -mhe=on -mx=5 -p "D:\migration\out\secrets-migration.7z" "D:\migration\staging\secrets\*"
```

- `-p` without a value makes 7-Zip prompt interactively, so the passphrase does not appear in shell history or process arguments.
- `-mhe=on` encrypts the archive headers (file names are not visible without the passphrase).
- Use a long, unique passphrase generated by a password manager; transmit it over a different channel from the archive (for example typed in person or read aloud) — never in the catalog, request messages, e-mail or an issue.
- Add only the `.7z` file to the catalog. Its SHA-256 is checked in transit like any other resource.
- On the destination, verify the hash (`client get` does this), then extract interactively. Test the archive before wiping anything; keep the original archive until the migration is accepted.

Because the encrypted archive still contains highly sensitive material, apply the same care to the destination files after extraction: restrict NTFS permissions, import keys into the right stores, then remove temporary staging copies when approved.

### Token-derived bundles (optional convenience)

When typing a passphrase on both ends is not practical, `lanmigrate bundle` can derive the AES-256 7z password from the shared LanMigrate token instead of prompting for a separate one:

```powershell
# Source: pack a folder using the token in the server config
python -m lanmigrate bundle pack "D:\migration\staging\secrets" "D:\migration\staging\secrets-migration.7z" --data "D:\migration\server-data"

# Destination: verify with the token in the client config, then extract
python -m lanmigrate bundle unpack "D:\Migration\incoming\secrets-migration.7z" "D:\Migration\secrets" --test
python -m lanmigrate bundle unpack "D:\Migration\incoming\secrets-migration.7z" "D:\Migration\secrets"
```

- The password is `PBKDF2-HMAC-SHA256(token, "lanmigrate-bundle-v1", 200000, 32 bytes)` rendered as 64 hex characters. The salt is a public, generic string (not reused from any private project); the secrecy comes from the token.
- Archives use `-t7z -mhe=on` (AES-256, encrypted headers) through the 7-Zip CLI, which is an optional external dependency. The core tool remains standard-library only.
- **Consequences to understand:**
  - Anyone who obtains the token (including the `LMG1-...` connection code) can derive the key and decrypt every token-derived bundle. Rotate the token after handling secrets if the code was widely shared, and re-pack bundles afterwards.
  - The derived password is passed to the local `7z` process as a command-line argument, so it is visible to local process listings / audit tooling on the machine running `bundle` while 7z runs. The raw token is never passed to 7z. For high-value secrets on a multi-user machine, prefer the interactive manual passphrase pattern above.
  - `--test`/`list` only read and verify the archive; `unpack` refuses a non-empty destination unless `--force` is passed (7z would otherwise overwrite same-named files).

## What must not be bulk-copied

| Material | Why | What to do instead |
|---|---|---|
| Browser profiles, cookies, `Login Data`, `Web Data`, `Local State` | Encrypted with DPAPI/machine keys; copying is unreliable and handing tokens around is dangerous | Sign in again manually on the destination |
| Credential vaults and keychains | Vault-bound or hardware-bound; copied vaults may be unusable or expose secrets | Export/import through the product's own secure mechanism |
| Application state bound to Windows user protection (DPAPI) | Cannot be decrypted by another user/machine; produces empty or broken state | Reconfigure, sign in, or use the vendor's sync/export if authorised |
| OS credential stores, service account passwords | Machine-bound and security-critical | Recreate with least privilege; use a password manager/secret process |
| Tokens in shell profiles, `.env` files, API keys in scripts | Easily leak into catalogs, logs or chat | Move inside the encrypted bundle; rotate after migration if exposure is suspected |
| Private keys and SSH configuration | High impact if exposed | Include in the encrypted bundle only, with explicit need |

In the reference migration, browser and terminal profiles could not be transported (or did not sync) and were handled manually — the project treats that as expected, not a failure.

## Network hardening checklist

- [ ] Use a trusted LAN / isolated VLAN; no guest Wi-Fi or public network.
- [ ] Do not configure router port forwarding, UPnP or DMZ for LanMigrate.
- [ ] On the source, allow inbound TCP 18870 only from the destination IP, private profile only:

  ```powershell
  New-NetFirewallRule -DisplayName "LanMigrate (destination only)" `
    -Direction Inbound -Action Allow -Protocol TCP -LocalPort 18870 `
    -RemoteAddress 192.168.50.11 -Profile Private
  ```

- [ ] Add UDP 18871 rule only if discovery is needed; otherwise start the server with `--no-discovery`.
- [ ] Bind to the LAN interface if the host has multiple networks (`server serve --host 192.168.50.10`).
- [ ] Remove the firewall rules when the migration is finished.
- [ ] Stop the server when the migration is finished; do not leave it running as a permanent file service.
- [ ] Keep `config.json`, `client.json`, connection codes, TLS private keys, the CA key and passphrases out of repositories, OneDrive/cloud sync folders, screenshots and chat.
- [ ] On networks you do not fully trust, enable native TLS (`certs create` → `server init --tls-cert ... --tls-key ...`) and give only `ca.crt` to the destination (`client configure --ca ...`); verify the CA SHA-256 fingerprint out of band.
- [ ] Limit inbox uploads: the inbox is only as safe as the token; check `<data>/inbox/` and `server inbox` after a session and remove files you did not expect.
- [ ] If a code or token was exposed, rotate the token immediately and regenerate any token-derived bundles.
- [ ] Keep both workstations patched and the source disk healthy (LanMigrate hashes files while reading them).

## Logs and privacy

- `server.log` records `timestamp <client-ip> "<METHOD> <path> HTTP/1.1" <status>` lines, plus start/stop and discovery warnings. It does **not** log tokens, request/reply bodies or file contents.
- Request and reply messages are stored in `requests/` for audit. Keep that directory private; apply a retention rule if messages mention internal details. They should never contain secrets.
- Client configuration and watch state are outside the repository; `.gitignore` also excludes `client.json`, `watch-state.json`, `data/`, `downloads/` and `*.part` to prevent accidental commits.

## Incident response

If a connection code, `config.json`, `client.json`, a TLS private key, the local CA key or a secrets archive passphrase is exposed:

1. **Contain:** stop `server serve` and disconnect the machine from untrusted networks if needed.
2. **Rotate the token:** delete `<data>/config.json`, run `server init` again (`--port` if customised), issue new connection codes and reconfigure the destination. Remember that clients configured with `--ca` keep their pinned CA in `client.json`; keep the CA unless the CA key itself was exposed.
3. **Remove exposed resources:** `server remove <id>` for anything that should no longer be offered; delete `--copy` copies with `--delete-copied`. If a file was already downloaded by an unknown party, treat it as disclosed. Review `<data>/inbox/` for unexpected uploads.
4. **Re-encrypt secrets:** create a new 7z archive with a new passphrase (or after rotating the token, for token-derived bundles) and rotate the actual credentials/keys that were inside. If the CA private key or a server private key was exposed, generate a new CA/server certificate with `certs create --force` in a fresh directory, redistribute `ca.crt` and reconfigure clients.
5. **Review evidence:** inspect `server.log` for unexpected client addresses and `requests/` for unexpected messages; check file access times on the source.
6. **Record and learn:** note the cause in the migration report and adjust the checklist (for example environment variables instead of `--code`, tighter firewall scope, shorter server lifetime).

If you find a vulnerability in LanMigrate itself, report it privately as described in [SECURITY.md](../SECURITY.md).
