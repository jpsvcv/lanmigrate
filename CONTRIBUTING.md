# Contributing to LanMigrate

Thanks for considering a contribution. LanMigrate aims to stay small,
dependency-free, auditable and safe to run on a fresh Windows workstation.

## Ground rules

- **No personal or customer data.** Never include real host names, IP
  addresses, account names, user directories, tokens, connection codes,
  passphrases, mail archives, conversation exports or company names in code,
  tests, issues, examples or documentation. Use fictional values such as
  `192.168.50.10`, `WS-OLD-01`, `alex` or `example.invalid`.
- **Standard library only** for runtime code. Do not add runtime dependencies.
- **Tests must not require internet access**, real credentials or a
  pre-existing data directory. They should start servers on ephemeral loopback
  ports and clean up temporary files.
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

Python 3.10 or newer is required. There is nothing to install to run the tests.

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
