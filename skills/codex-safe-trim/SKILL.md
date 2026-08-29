# Codex Safe Trim Skill

Use this skill when a local Codex conversation is too large, slow, or compact-failing and the user asks for a backup-first recovery attempt.

## Rules

- Start read-only with `inspect` or `health`.
- Close Codex before `apply` or `restore`.
- Never use real rollout files in public issues or examples.
- Always classify and verify the manifest before apply. Apply only when
  `classify` reports `applyable`. Rebuild the candidate if the source rollout
  changed after candidate build or if line cap passes but byte cap fails.
- Use default human-readable summaries for operators. Use `--json` only when a
  tool needs raw machine output.
- Do not print apply commands for rejected, stale, already-applied,
  active-writer, or verify-failed packages.
- Use default safe mode unless the user explicitly needs private maximum-context recovery; use `--mode full-context` only then. Full-context additionally preserves developer rows. The `session_meta` record is always preserved (in every mode) because Codex will not resume a rollout that does not start with it.
- Run metadata audit when sidebar/title/state recovery matters. Rollout preservation alone is not complete recovery if metadata audit fails.
- Keep sidebar/archive repair and Codex SQLite log/WAL maintenance separate
  from trim apply.
- Preserve the backup path, `apply_result.json`, rollback command, and
  `unexpected_change_count` in your final report.

## Flow

```bash
codex-safe-trim inspect --codex-home ~/.codex
codex-safe-trim build-candidate --thread-id <id> --out ./candidate
codex-safe-trim classify --manifest ./candidate/manifest.json --check-closed
codex-safe-trim verify --manifest ./candidate/manifest.json
codex-safe-trim metadata-audit --codex-home ~/.codex --thread-id <id> --expected-title "<title>"
codex-safe-trim apply --manifest ./candidate/manifest.json --metadata-audit --thread-id <id> --expected-title "<title>"
```

Restore:

```bash
codex-safe-trim restore --manifest ./candidate/manifest.json --backup <backup-file-from-manifest>
```
