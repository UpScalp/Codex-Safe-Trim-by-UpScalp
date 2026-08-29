# Recovery Runbook

## Before You Start

Close Codex completely. Do not trim a live conversation file while Codex is open.
When running under WSL, also close Windows Codex Desktop. The guard checks Linux
processes and Windows `Codex.exe` / Codex processes when it can, but you should
not rely on `--force` unless you have independently confirmed Codex is closed.

## Inspect

```bash
codex-safe-trim inspect --codex-home ~/.codex
```

Look for unusually large rollout files or files with high counts of tool output, reasoning, token telemetry, or compaction rows.

## Build Candidate

```bash
codex-safe-trim build-candidate --thread-id <thread-id> --out ./candidate
```

Use maximum-context mode only when needed for private local recovery:

```bash
codex-safe-trim build-candidate --thread-id <thread-id> --out ./candidate --mode full-context
```

This creates:

- `candidate/manifest.json`
- `candidate/<rollout>.candidate.jsonl`
- `codex-safe-trim-backups/<timestamp>/<rollout>.jsonl` beside the source rollout, unless `--backup-root` is supplied

Preserve the backup path until the recovered conversation and sidebar
visibility have been checked. Candidates are single-use: if the source rollout
changes after this step, rebuild the candidate instead of applying the old one.
The build summary shows the target label, package path, original and candidate
bytes/lines, byte and line cap status, raw manifest path, rollback command, and
next action. Use `--json` only when another tool needs the raw manifest output.

If the build says the package is `rebuild_required`, do not continue to apply.
The common cause is a line-count pass with a byte-cap failure because retained
rows are too large. Rebuild with a smaller active window or inspect whether the
protected visible rows themselves exceed the byte target.

## Classify

```bash
codex-safe-trim classify --manifest ./candidate/manifest.json --check-closed
```

Only a single selected manifest classified as `applyable` may proceed to
`apply`. The other statuses are command stoppers:

- `check_only_already_applied`: do not apply; run health/sidebar checks only.
- `rebuild_required`: rebuild from the current source; do not apply.
- `stale_package_rebuild_required`: source changed since build; rebuild in a
  closed-Codex window.
- `verify_failed_do_not_apply`: inspect failures before rebuilding.
- `active_writer_closed_rebuild_required`: Codex may still be active or cannot
  be proven closed; close Codex and rebuild.

Do not put accepted, rejected, stale, and already-applied manifests in one
command block. Select one target/package at a time.

## Verify

```bash
codex-safe-trim verify --manifest ./candidate/manifest.json
```

Do not apply unless verification returns `ok: true` and `classify` reports
`applyable`.

`verify` is a pre-apply check. It proves the source, backup, and candidate still
match the manifest before mutation. If the source changed after candidate build,
`apply` must refuse and tell you to rebuild the candidate. After `apply`, the
source rollout has intentionally been replaced by the candidate, so re-running
`verify` against the same manifest can report a source hash mismatch.

## Apply

```bash
codex-safe-trim apply --manifest ./candidate/manifest.json
```

If Codex is running, the command refuses to mutate. The command prints an
immediate `Working... preflight started` line, then prints an operator summary
instead of a raw JSON blob. The summary includes target label, package path,
original/candidate readback, apply result, observer `unexpected_change_count`,
raw-detail artifact path, rollback command, and exact next action. The full raw
result is written to `apply_result.json`; use `--json` only for machine output.

Under WSL, the process guard must be able to inspect Windows Codex Desktop
state. If Windows process probing is unavailable, the tool fails closed instead
of guessing that Codex is closed.

For sidebar/state readback, run:

```bash
codex-safe-trim metadata-audit --thread-id <thread-id> --expected-title "<title>"
codex-safe-trim apply --manifest ./candidate/manifest.json --metadata-audit --thread-id <thread-id> --expected-title "<title>"
```

If metadata audit fails, treat the result as content preserved but
metadata/sidebar still needing manual recovery.

Sidebar, archived, hidden-thread, title, preview, and project-list issues are
metadata recovery issues, not proof that the trim content failed. Keep those
repairs separate from trim apply.

Large Codex SQLite log databases, WAL files, or multiple state DBs are separate
closed-Codex maintenance issues. Do not silently fold them into a Safe Trim
apply.

## Restore

Close Codex, then run:

```bash
codex-safe-trim restore --manifest ./candidate/manifest.json --backup <backup-file-from-manifest>
```

## Troubleshooting

If protected rows exceed the target line budget, the tool refuses to prune them. Increase `--max-lines` or avoid trimming that thread.

If metadata audit reports suspicious values such as `title='1'`, empty title,
archived state, missing rollout path, or unexpected read-only sandbox policy, do
not claim full recovery. The rollout may be restored while Codex Desktop sidebar
metadata still needs manual repair.
