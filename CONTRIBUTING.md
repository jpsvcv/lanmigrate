# Contributing to LanMigrate

Thanks for considering a contribution. LanMigrate aims to stay small,
standard-library-first, auditable and safe to run on a fresh Windows
workstation.

## Ground rules

- **No personal or customer data.** Never include real host names, IP
  addresses, account names, user directories, tokens, connection codes,
  passphrases, mail archives, conversation exports or company names in code,
  tests, issues, examples or documentation. Use fictional values such as
  `192.168.50.10`, `WS-OLD-01`, `alex` or `example.invalid`.
- **Standard library only** for the core runtime (server, client, recovery,
  TLS transport). Do not add required runtime dependencies. Optional helpers
  may rely on optional extras or external tools only when those are explicitly
  documented and gracefully skipped: `certs create` needs `cryptography`
  (`lanmigrate[tls]`), and `bundle` needs the 7-Zip CLI. Tests must skip (not
  fail) when an optional tool is missing.
- **Tests must not require internet access**, real credentials or a
  pre-existing data directory. They should start servers on ephemeral loopback
  ports, use fictional data only, and clean up temporary files. Long-path
  tests must generate their own fictional paths.
- **Keep it backward compatible** within 1.x. If the wire protocol changes,
  update `docs/protocol.md` and the version in `lanmigrate/common.py`.
- **Security first.** Discuss large behavioral changes in an issue before
  opening a pull request.

## Development setup

```powershell
git clone <your-fork-url> lanmigrate
cd lanmigrate
python -m unittest discover -s tests -v
python -m lanmigrate --help
```

Python 3.10 or newer is required. Nothing needs to be installed to run the
tests; the TLS and bundle tests run when `cryptography` and the 7-Zip CLI are
available and are skipped otherwise.

## Style

- Follow PEP 8 with a line length of about 110 characters (configured in
  `pyproject.toml` for Ruff).
- Keep user-facing messages in English and actionable.
- Avoid logging or printing tokens, connection codes, message bodies or
  local file paths to stdout in normal operation.
- New CLI behavior needs a test that drives the CLI entry point and a mention
  in `README.md` and `docs/protocol.md` if the API is affected.

## Pull requests

1. Describe the problem and the chosen approach.
2. Confirm that `python -m unittest discover -s tests -v` passes locally.
3. Confirm that no secrets or personal identifiers appear in the diff.
4. Keep commits focused; one logical change per commit is ideal.

By contributing you agree that your contributions are licensed under the MIT
License in this repository.
