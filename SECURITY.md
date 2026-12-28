# Security Policy

## Supported versions

| Version | Supported |
|---|---|
| 1.1.x | Yes |
| 1.0.x | No (upgrade recommended: 1.1.0 adds optional native TLS and inbox upload controls) |

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Use GitHub's private vulnerability reporting on this repository
(**Security → Report a vulnerability**) and include:

- a short description of the issue and its impact;
- the affected version and command or endpoint involved;
- reproduction steps or a proof of concept using **fictional** data only;
- any suggested mitigation.

Never include real tokens, connection codes (`LMG1-...`), passphrases,
credentials, personal data, real IP addresses or host names in a report.
If a real secret was exposed, rotate it first (see "Token rotation" below).

You can expect an acknowledgement as soon as practical. This is a
volunteer-maintained project, so no fixed response time is guaranteed.

## Design security notes

LanMigrate is designed for a **trusted local network**. Keep the following in
mind when deploying or reviewing it:

- **Transport:** plain HTTP by default; traffic is neither encrypted nor
  protected against on-path modification within the LAN. Optional native TLS
  1.2+ is available (`server init --tls-cert ... --tls-key ...`, or generate
  certificates with `certs create`). With `client configure --ca ca.crt` the
  destination pins that local CA. Without TLS, use a VPN or an isolated VLAN.
- **Authentication:** a random bearer token is generated on first run and
  required on every `/api/*` endpoint. Comparison uses `hmac.compare_digest`.
  TLS authenticates the server, not the client; the token remains the client
  credential.
- **Connection codes:** `LMG1-...` values are reversible base64url encodings of
  the server URL and token. They are credentials, not encryption.
- **Downloads:** served files are selected by catalog ID; arbitrary paths are
  never accepted from clients. Catalog IDs and request IDs are validated
  against strict patterns before being used to build file paths.
- **Writes:** the request queue accepts client-supplied JSON limited to 64 KiB
  body size and 16 KiB per message/reply. The authenticated inbox
  (`PUT /api/inbox/<name>`) accepts one file at a time, up to 1 GiB, using a
  validated single filename, a hidden temp file and atomic rename, with an
  optional `X-Checksum-Sha256` check and HTTP 409 on existing files unless
  `overwrite=1`. Inbox files are not auto-cataloged. HTML is never rendered or
  served, and responses use `X-Content-Type-Options: nosniff`.
- **Token-derived bundles:** `bundle` derives the 7z password from the token
  with PBKDF2-HMAC-SHA256 (public salt `lanmigrate-bundle-v1`); anyone holding
  the token can decrypt such bundles, and the derived password is visible in
  local 7z process arguments while the command runs. Use a manual passphrase
  for high-value secrets on multi-user machines.
- **Recovery:** `lanmigrate recover` never overwrites existing files, rejects
  unsafe manifest paths (absolute, drive, `..`, NUL, symlink/junction
  ancestors) and verifies SHA-256 before and after promotion.
- **Sensitive-name guard:** files with credential-like names are refused by
  `server add` unless `--allow-sensitive` is passed explicitly. The guard is a
  safety net, not a guarantee — review what you publish.
- **Logs:** request paths and statuses are logged; tokens and message bodies
  are not.
- **Data is not code:** request/reply content must never be executed
  automatically by an agent or script.

## Token rotation

If a connection code or `config.json` was exposed:

1. Stop the server (`Ctrl+C`).
2. Delete `<data>/config.json` (the catalog and requests are kept).
3. Run `server init --data <data> [--port N]` again.
4. Generate a new connection code with `server connection --host <source-IP>`.
5. Reconfigure every destination with the new code.

The old token is invalid immediately; further API calls receive HTTP 401.
Deleting `config.json` also removes stored TLS paths, so pass
`--tls-cert`/`--tls-key` to `server init` again if the server was using TLS
(when `config.json` still exists, `server init` keeps the stored TLS settings;
`--no-tls` returns to plain HTTP). If the token was used with `bundle`,
re-pack those archives after rotating. If a TLS private key or the local CA key
is exposed, regenerate the certificates (`certs create --force` in a fresh
directory), redistribute `ca.crt` and reconfigure clients.

## Firewall guidance

Only allow the ports you need, from the addresses that need them, on the
private network profile:

- TCP 18870 (HTTP API) from the destination workstation only;
- UDP 18871 (discovery) optional, only from the destination subnet;
- never configure router port forwarding, DMZ or UPnP for LanMigrate.

Remove temporary rules after the migration.
