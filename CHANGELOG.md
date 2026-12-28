# Changelog

All notable changes to LanMigrate are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/).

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
