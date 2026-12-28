# Security model

LanMigrate is a LAN tool for moving files between two workstations you control. Its security model is intentionally simple: **a trusted local network, one random bearer token, integrity checks on every byte, and a hard separation between ordinary migration files and secrets.** This document describes what is protected, what is not, and how to use the tool without creating new risks.

## Trust boundary

```text
   Trusted LAN segment (you control both ends)
   ┌───────────────────────────────┐        ┌───────────────────────────────┐
   │ Source workstation            │  HTTP  │ Destination workstation       │
   │  - catalog + files            │◄──────►│  - client config (url, token) │
   │  - config.json (token)        │  LAN   │  - verified downloads         │
   │  - request queue              │        │  - watch state                │
   │  - encrypted secrets archive  │        │  - encrypted secrets archive  │
   └───────────────────────────────┘        └───────────────────────────────┘
             │                                          │
             └──── 7-Zip AES-256 bundle + passphrase exchanged out of band ────┘
```

**In scope of the protection**

- Unauthorized devices on the same network cannot list the catalog or download files without the token.
- Accidental corruption or truncation in transit is detected by size and SHA-256.
- A destination cannot ask the server for arbitrary filesystem paths.
- Credential-like files are blocked from the catalog by default.
- Secrets can be moved encrypted, with headers encrypted too, as a single archive.

**Out of scope**

- An attacker who can observe LAN traffic (HTTP is plaintext; the token and files can be read on-path).
- An attacker who can modify traffic in both directions (there is no transport integrity or server authentication; a man-in-the-middle could alter catalog metadata and files consistently).
- A compromised endpoint (malware on the source or destination can read the files and token directly).
- Internet-facing deployment, multi-tenant access control or per-user permissions.
- Malicious operators: anyone with the token can read the catalog, download files, create requests and reply to them.

If the network is not fully trusted, run LanMigrate inside a VPN, a dedicated VLAN, or behind a TLS reverse proxy you control. The client already accepts `https://` URLs in connection codes.

## Assets

| Asset | Where it lives | Protection |
|---|---|---|
| Curated migration files | Anywhere readable by the source user (referenced) or `<data>/files/` (`--copy`) | Bearer token; sensitive-name guard at publish time |
| Access token | `<data>/config.json` (source); client config (destination) | File permissions (0600 best effort), never logged |
| Connection code (`LMG1-...`) | Terminal output; pasted into `configure` or an env var | Treated as a password; shared only over a trusted channel |
| Request/reply messages | `<data>/requests/*.json` | Token-protected API; 16 KiB limit; never include secrets |
| Encrypted secrets archive | Catalog resource + destination download | 7-Zip AES-256 with encrypted headers; passphrase out of band |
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
| Secrets in transit readable on LAN | None at the HTTP layer — use an encrypted 7z bundle for secrets; use VPN/TLS if the LAN is untrusted | Archive filename/metadata visible; contents AES-256 |
| Eavesdropping on ordinary files | Plain HTTP | Use VPN/TLS if file contents are sensitive |
| On-path modification of downloads | Client verifies size + SHA-256 from metadata; metadata itself is not authenticated at the transport layer | A simultaneous on-path attacker controlling both metadata and bytes is out of scope |
| Oversized or malformed request bodies | 64 KiB body limit (413, connection closed); JSON object required; messages/replies limited to 16 KiB | Memory use per connection is bounded; many concurrent connections are not rate-limited |
| Stored/reflected XSS via messages | API serves JSON only with `nosniff`; no HTML rendering anywhere | Third-party tools reading the API must escape text |
| Social engineering through request messages ("run this command") | Documentation and tooling treat messages as data; the tool executes nothing; agent workflow requires human approval for actions | Operator discipline |
| Log leakage | Server log records address, method, path and status; not tokens, bodies or replies | Request IDs appear in paths (harmless) |
| Token rotation not automatic | Manual: delete `config.json`, re-run `server init`, redistribute codes | Old codes stop working with 401 |
| Discovery leaks presence | Reply contains only service, version and HTTP port; can be disabled with `--no-discovery` | LAN peers can still see the TCP port is open |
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
- [ ] Keep `config.json`, `client.json`, connection codes and passphrases out of repositories, OneDrive/cloud sync folders, screenshots and chat.
- [ ] If a code was exposed, rotate the token immediately.
- [ ] Keep both workstations patched and the source disk healthy (LanMigrate hashes files while reading them).

## Logs and privacy

- `server.log` records `timestamp <client-ip> "<METHOD> <path> HTTP/1.1" <status>` lines, plus start/stop and discovery warnings. It does **not** log tokens, request/reply bodies or file contents.
- Request and reply messages are stored in `requests/` for audit. Keep that directory private; apply a retention rule if messages mention internal details. They should never contain secrets.
- Client configuration and watch state are outside the repository; `.gitignore` also excludes `client.json`, `watch-state.json`, `data/`, `downloads/` and `*.part` to prevent accidental commits.

## Incident response

If a connection code, `config.json`, `client.json` or a secrets archive passphrase is exposed:

1. **Contain:** stop `server serve` and disconnect the machine from untrusted networks if needed.
2. **Rotate the token:** delete `<data>/config.json`, run `server init` again (`--port` if customised), issue new connection codes and reconfigure the destination.
3. **Remove exposed resources:** `server remove <id>` for anything that should no longer be offered; delete `--copy` copies with `--delete-copied`. If a file was already downloaded by an unknown party, treat it as disclosed.
4. **Re-encrypt secrets:** create a new 7z archive with a new passphrase and rotate the actual credentials/keys that were inside.
5. **Review evidence:** inspect `server.log` for unexpected client addresses and `requests/` for unexpected messages; check file access times on the source.
6. **Record and learn:** note the cause in the migration report and adjust the checklist (for example environment variables instead of `--code`, tighter firewall scope, shorter server lifetime).

If you find a vulnerability in LanMigrate itself, report it privately as described in [SECURITY.md](../SECURITY.md).
