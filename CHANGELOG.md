# Changelog

All notable changes to LanMigrate are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-28

### Added

- **Long-path recovery utility** (`lanmigrate recover`, `lanmigrate/recover.py`):
  identifies verified, missing, conflicting, unrecoverable and unsafe files
  against a manifest (auto-generated from a ZIP archive or source directory, or
  supplied with `--manifest`); extracts only missing files without ever
  overwriting existing ones; uses Windows extended-length paths (`\\?\` and
  `\\?\UNC\`); verifies size and SHA-256 before and after atomic promotion;
  supports `--dry-run`, `--emit-manifest`, `--report` and `--json`; exits with
  code 3 when residual issues remain. Documented in `docs/recovery.md` and
  validated with fictional long-path archives; it closes the long-path gap
  recorded in the v1.0.0 case study.
- **Optional native TLS/HTTPS**: `server init/serve --tls-cert/--tls-key`
  (TLS 1.2+ via the standard-library `ssl` module), `server init --no-tls`,
  `server connection --https`, client `--ca` certificate pinning stored in the
  client configuration, discovery replies carrying `"tls": true` and
  `client discover` printing `https://` URLs.
- **Optional certificate helper** (`lanmigrate certs create`, `lanmigrate/certs.py`):
  generates a local CA and server certificate/key pair in PEM format with SANs
  (`--ip`, `--dns`), prints SHA-256 fingerprints, refuses to overwrite without
  `--force`. Requires the optional `cryptography` package
  (`pip install 'lanmigrate[tls]'`).
- **Authenticated inbox uploads**: `PUT /api/inbox/{name}` and `GET /api/inbox`
  on the same port and token; streaming upload to a hidden temp file, atomic
  rename, 1 GiB default limit, `?overwrite=1`, optional `X-Checksum-Sha256`
  verified server-side, HTTP 409 on conflicts, safe single-filename validation.
  New CLI commands `client upload` and `server inbox`.
- **Optional token-derived encrypted bundles** (`lanmigrate bundle pack|list|unpack`):
  AES-256 7z archives with encrypted headers, password derived from the shared
  token with PBKDF2-HMAC-SHA256 (public salt); uses the external 7-Zip CLI.
- `docs/recovery.md` and new tests (`tests/test_v110.py`): long-path fictional
  archives, dry-run, conflicts, path traversal, checksum mismatch, source
  directory mode, TLS with CA pinning and rejection, certificate generation,
  inbox uploads (auth, overwrite, checksum, path safety) and bundle round-trips.

### Changed

- Version bumped to 1.1.0 (`common.VERSION`, `pyproject.toml`, docs).
- Unsupported methods now return `Allow: GET, POST, PUT` (405 for others).
- README, protocol, architecture, security model, operator playbook, case
  study, troubleshooting, SECURITY and CONTRIBUTING updated for the new
  features, including validation notes for the recovery utility (tests use
  fictional long-path archives; real migration data is not published).
- README, architecture, operator playbook and agent workflow now state up
  front that the whole migration can be assisted by AI agents on both
  computers that talk and interact with each other through LanMigrate, with a
  human operator in control of approvals, secrets and acceptance.
- Test suite now has 56 tests.

## [1.0.0] - 2026-12-27

First public release.

### Added

- Curated file catalog with persistent metadata (`catalog.json`), lazy
  SHA-256 refresh and optional copy-into-store mode.
- Token-protected HTTP API (standard library only) with catalog listing,
  metadata retrieval and streaming downloads.
- HTTP range downloads (206/416) with `.part` resume and final size + SHA-256
  verification in the client.
- Idempotent downloads, conflict refusal and `--force` override.
- Request/reply queue for operator or agent hand-offs, with `requests`,
  `reply`, `request`, `await` and `watch` commands (deduplicated locally).
- Optional UDP discovery responder and client `discover` command.
- `LMG1-...` connection codes with local client configuration stored outside
  the repository.
- Sensitive-name guard for credential-like filenames.
- End-to-end test suite (36 tests) using only the standard library.
- Documentation: architecture, protocol, security model, operator playbook,
  agent workflow, anonymized case study and troubleshooting.
