# Long-path recovery

`lanmigrate recover` is a Windows-first, standard-library recovery utility for the
failure mode recorded in the [case study](case-study.md): an archive was only
partially extracted because some member paths exceed the legacy 260-character
`MAX_PATH` limit, and the remaining files must be identified and recovered
without overwriting anything that already exists on the destination.

It can also be used after any incomplete copy or extraction, with a ZIP archive
**or** a plain source directory as the reference.

> **Scope.** The reference migration described in the case study was a success;
> the long-path limitation it surfaced is the gap this utility closes.
> `lanmigrate recover` handles that class of failure end to end —
> identification, extended-length paths, selective non-overwriting recovery,
> SHA-256 verification and a JSON report. Validation in this repository uses
> fictional archives with member paths longer than 260 characters, because the
> real migration data is private and is not published here.

---

## What the utility does

1. **Builds or loads a manifest** — the list of expected files with relative
   path, size and SHA-256.
   - With `--manifest FILE`, the manifest is loaded and validated.
   - Without it, a manifest is generated from `--archive` (every regular file
     member of the ZIP is streamed and hashed) or from `--source-dir` (every
     regular file in the tree is read and hashed). `--emit-manifest FILE` saves
     that generated manifest and exits, so the same reference can be reused.
2. **Identifies what is present and what is missing** in `--dest`.
   - Existing file with the same size and SHA-256 → `present_verified`.
   - Existing file with different content → `conflict_mismatch` (never overwritten).
   - Existing non-file (directory, reparse point, etc.) → `conflict_not_file`.
   - Missing file present in the source with matching content → recovered (or
     planned with `--dry-run`).
   - Missing file absent from the source → `missing_unrecoverable`.
3. **Selectively extracts only the missing files**, never the whole archive.
   Every file is first written to a unique temporary file in the destination
   directory, verified against the manifest (size + SHA-256), and only then
   renamed into place. A no-overwrite check runs immediately before the rename.
   A failed or mismatched extraction removes its temporary file.
4. **Supports long paths.** On Windows every filesystem operation uses an
   extended-length path (`\\?\C:\...` for local paths, `\\?\UNC\server\share\...`
   for UNC paths), so member paths longer than 260 characters do not depend on
   the machine having the `LongPathsEnabled` policy enabled.
5. **Writes a JSON report** (`--report FILE` or `--json`) with a summary and one
   entry per expected file, including status, expected/actual size and SHA-256,
   and an error message when something could not be recovered.
6. **Never writes anything in `--dry-run`** — not even the destination directory.
   It prints the plan and the same summary counts (`would_recover`).

## Long-path handling details

`extended_path()` in `lanmigrate/recover.py` converts every absolute path to its
extended-length form on Windows before calling `os.*`/`open()`:

| Input | Extended form |
|---|---|
| `C:\Migration\dest\docs\...\file.md` | `\\?\C:\Migration\dest\docs\...\file.md` |
| `\\server\share\dir\file.md` | `\\?\UNC\server\share\dir\file.md` (UNC) |
| non-Windows | unchanged absolute path |

The `\\?\` prefix disables path normalisation, so the utility also validates
paths itself before joining them to the destination:

- paths must be relative to the destination (no leading `/` or `\`, no drive
  letter or `:` stream separator, no NUL byte);
- `..` segments are rejected (`.` and empty segments are ignored);
- duplicate paths (case-insensitive on Windows) are rejected in the manifest;
- no existing ancestor of a target file may be a symlink or Windows junction
  (otherwise the write could escape the destination tree).

Offending manifest entries are reported as `unsafe_path` and skipped. Entries
inside a ZIP that fail validation, are duplicated or cannot be read are not put
in the generated manifest; they are listed under `skipped_unsafe` in the
manifest and under `ignored_source_entries` in the report.

## Manifest format

```json
{
  "version": 1,
  "tool": "lanmigrate",
  "created_at": "2026-12-28T10:00:00+00:00",
  "source": "docs-archive.zip",
  "entries": [
    {
      "path": "docs/2026/guide/release-notes.md",
      "size": 1234,
      "sha256": "64 lowercase hex characters"
    }
  ]
}
```

- `path` is relative, forward-slash separated.
- `sha256` must be exactly 64 hexadecimal characters.
- `size` must be a non-negative integer.
- Duplicate paths, malformed hashes or negative sizes make the manifest invalid
  and the command exits with code 1.
- Generated manifests may include `skipped_unsafe` / `ignored` arrays for
  entries that were skipped while scanning the source.

## File statuses

| Status | Meaning | Blocking? |
|---|---|---|
| `present_verified` | Destination file exists and matches size + SHA-256 | No |
| `conflict_mismatch` | Destination file exists with different content; left untouched | Yes |
| `conflict_not_file` | Destination path exists but is not a regular file; left untouched | Yes |
| `missing_recovered` | File was missing, extracted from the source, verified and renamed into place | No |
| `missing_would_recover` | Dry-run only: file is missing and available in the source with matching size | No |
| `missing_unrecoverable` | File is missing and is not in the source (or manifest/archive size differs) | Yes |
| `missing_failed` | Extraction/copy/verification failed; temporary file removed | Yes |
| `unsafe_path` | Manifest path failed safety validation or crosses a link/junction | Yes |

### Summary counts

```json
{
  "expected": 4,
  "present_verified": 1,
  "missing": 3,
  "recovered": 2,
  "would_recover": 0,
  "conflicts": 1,
  "unrecoverable": 0,
  "failed": 0,
  "unsafe_paths": 0,
  "ok": false
}
```

`ok` is `true` only when there are no blocking statuses and — outside dry-run —
every expected file is either `present_verified` or `missing_recovered`.

### Exit codes

| Code | Meaning |
|---|---|
| `0` | All expected files are verified/recovered, or (dry-run) every expected item is planned or already verified |
| `1` | Fatal error: invalid arguments, missing archive/source/manifest, invalid manifest, unreadable ZIP |
| `3` | Recovery completed but residual issues remain (conflict, unrecoverable, failed, unsafe path) |
| `2` | Invalid command-line usage (argparse) |
| `130` | Interrupted with Ctrl+C |

## Running it

The examples use fictional data (`D:\migration\docs-archive.zip` and
`D:\migration\dest`). Either AI agent (or the human operator) can run the
command on the computer that holds the archive and the destination.

```powershell
# 1. Inspect the plan without writing anything
python -m lanmigrate recover --archive "D:\migration\docs-archive.zip" `
  --dest "D:\migration\dest" --dry-run --report "D:\migration\reports\plan.json"

# 2. Recover the missing files (existing files are never overwritten)
python -m lanmigrate recover --archive "D:\migration\docs-archive.zip" `
  --dest "D:\migration\dest" --report "D:\migration\reports\recovery.json"

# 3. Re-run to verify: every file should now be present_verified
python -m lanmigrate recover --archive "D:\migration\docs-archive.zip" `
  --dest "D:\migration\dest" --dry-run --json

# Reuse a saved manifest (for example generated when the archive was created)
python -m lanmigrate recover --archive "D:\migration\docs-archive.zip" `
  --dest "D:\migration\dest" --manifest "D:\migration\reports\manifest.json"

# Generate a manifest only
python -m lanmigrate recover --archive "D:\migration\docs-archive.zip" `
  --emit-manifest "D:\migration\reports\manifest.json"

# Recover from a plain source directory instead of a ZIP
python -m lanmigrate recover --source-dir "D:\migration\docs-source" `
  --dest "D:\migration\dest" --dry-run
```

### Options

| Option | Description |
|---|---|
| `--archive ZIP` | Source ZIP archive; mutually exclusive with `--source-dir` |
| `--source-dir DIR` | Source directory tree; mutually exclusive with `--archive` |
| `--dest DIR` | Destination directory to inspect/recover. Required unless `--emit-manifest` is used. Not created in `--dry-run` |
| `--manifest FILE` | Expected-files manifest JSON. If omitted, generated from the source |
| `--emit-manifest FILE` | Write a manifest generated from the source and exit (no recovery) |
| `--dry-run` | Report what would be done; write nothing |
| `--report FILE` | Write the JSON report to a file (parent directory must exist or is created) |
| `--json` | Print the full report JSON to stdout |

Human-readable output without `--json` shows the summary line, `result: OK` or
`result: INCOMPLETE`, and one line per blocking item on stderr.

## Dry-run behaviour and limits

In dry-run mode the destination is only read:

- existing files are still hashed and classified (`present_verified` or
  `conflict_mismatch`);
- missing files are checked for presence in the source and for a matching
  declared size (`missing_would_recover`, `missing_unrecoverable` or
  `missing_failed`).

For ZIP archives and source directories the dry-run does **not** hash the
source content (that would require reading every missing file); checksum
verification of the extracted bytes happens during the real run and again
after the rename. A file whose source content is corrupt will therefore be
reported as `missing_failed` during the real run, not during the dry-run.

## Safety guarantees

- **No overwrite, ever.** Only paths that did not exist at inspection time are
  written; the final rename is preceded by a fresh existence check. Conflicting
  files are reported, not replaced.
- **Atomic promotion.** Each recovered file is written to a unique
  `.lanmigrate-<id>.part` file in the target directory, verified, then renamed.
  Temporary files are removed on any failure.
- **Path confinement.** Absolute paths, drive letters, `..`, NUL bytes, colons
  and symlink/junction ancestors are rejected (`unsafe_path`).
- **Verification.** A recovered file is hashed again after the rename; if it
  does not match the manifest it is removed and reported as `missing_failed`.
- **No network access and no external tools.** The recovery module uses only
  the Python standard library.

## Relation to the case-study gap

The v1.0.0 case study reported that about 170 Markdown documents in a local
archive failed to extract because of long Windows paths and were left as a
residual gap. `lanmigrate recover` is the concrete tool for that class of
problem:

- `--dry-run` lists exactly which files are missing versus verified;
- extended-length paths let it reach the long destination paths;
- selective extraction recovers only what is missing;
- SHA-256 verification and the JSON report give auditable evidence of what was
  recovered and what still needs attention.

`lanmigrate recover` closes that gap: on the real archive and destination the
first `--dry-run` lists exactly which files are missing versus verified, the
real run recovers only the missing ones, and the JSON report is the auditable
evidence of the result. The automated validation in this repository uses
fictional archives with >260-character member paths (see below), since the real
migration data is not published here.

## Tests

`tests/test_v110.py` contains the recovery test class `RecoveryTests`, using
only fictional files and paths:

- manifest generation from a ZIP with member paths longer than 260 characters;
- dry-run does not create the destination directory;
- recovery of long-path files on Windows, leaving verified files untouched and
  refusing to overwrite conflicting files;
- manifest checksum mismatch → `missing_failed`, no output file, no temp files;
- unrecoverable and unsafe manifest paths (`../`, absolute, missing from ZIP);
- source-directory recovery, `--emit-manifest`, `--report`, `--json`, second-run
  verification (all `present_verified`);
- manifest validation and Markdown report rendering;
- path-safety unit checks and the Windows extended-path prefix.

Run the whole suite from the repository root:

```powershell
python -m unittest discover -s tests -v
```
