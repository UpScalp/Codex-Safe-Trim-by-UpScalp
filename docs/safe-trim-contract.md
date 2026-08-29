# Safe Trim Contract

Codex Safe Trim is built around a narrow recovery contract.

## Invariants

1. The source rollout is copied to a backup before any candidate is produced.
2. The backup hash must match the source hash at candidate-build time.
3. Candidate JSONL must parse without errors.
4. Canonical `response_item:message` rows for `user` and `assistant` roles are preserved byte-for-byte by default.
4a. `--canonical-window` is off by default and is the only mode that opts out of invariant 4. It drops canonical `response_item:message` rows that appear **before the latest `compacted` record** — turns the compaction's `replacement_history` has already superseded for model replay. It never touches canonical rows after the compaction boundary (the live tail), never touches `event_msg` echoes (so the visible transcript is not emptied the way `--dedupe-event-echoes` empties it), and never touches the compaction summary itself. It **refuses to run** when the thread has no `compacted` record, because then nothing is superseded and dropping canonical rows would delete live conversation. It is EXPERIMENTAL and unproven to the standard of the other invariants: it removes real canonical history and relies on the latest compaction summary being intact, so the model's memory of the pre-compaction span survives only through that summary. The manifest records a `canonical_window` policy block and a distinct `strategy` value so an applied package is self-describing. Reach for it only when a thread is slow to *open*, keep the backup, and confirm the thread resumes and renders before trusting it.
5. Canonical `developer` message rows are preserved only with `--mode full-context` or `--preserve-developer`.
6. The `session_meta` record is preserved in every mode and remains the first line of the candidate. Codex refuses to resume a rollout that does not start with session metadata, so dropping it corrupts the rollout regardless of privacy mode.
7. Visible `event_msg:user_message` and `event_msg:agent_message` rows are preserved byte-for-byte by default. These rows are UI echoes: each one duplicates a canonical `response_item:message` row that is already preserved under invariant 4, so on a long thread they account for roughly half of all preserved rows. `--dedupe-event-echoes` opts out of preserving them; see invariant 7a.
7a. `--dedupe-event-echoes` is off by default and **removes the visible transcript** — see Non-Goals before using it. It refuses to run unless every echo has a canonical counterpart: if a rollout holds more `event_msg:agent_message` rows than `response_item:message:assistant` rows (or the same for the user role), the build fails before writing anything, because dropping those rows would destroy conversation content rather than duplication. When it does run, invariant 4 still holds — no canonical row is ever removed by dedup, and the line cap still refuses to prune canonical rows. The manifest records `dedupe_event_echoes`, the observed `echo_dedup_counts`, and a distinct `strategy` value so an applied package is self-describing.
8. The latest `compacted` marker may be retained; older compaction ballast is removable.
9. Hidden ballast rows may be removed: reasoning, tool calls, tool outputs, token telemetry, turn context, patch output, web-search output, and similar high-volume non-visible records.
10. `apply` and `restore` refuse to mutate while Codex appears to be running unless `--force` is passed.
11. `apply` and `restore` write through same-directory temporary files and atomic replacement.
12. Restore uses a backup path and, when a manifest is supplied, verifies backup hash before writing.
13. Candidates are single-use. If the source rollout changes after candidate build, apply refuses and the candidate must be rebuilt.
14. After apply or restore, the tool reports a proof/readback object with post-mutation hashes, JSONL parse health, and optional metadata audit status.
15. Metadata audit is read-only. It can warn that content was preserved while sidebar/title/state metadata still needs manual recovery.
16. Candidate byte cap and line cap are both safety gates. Passing line count
    is not sufficient when retained rows are too large.
17. A manifest must classify as `applyable` before mutation. `rebuild_required`,
    `stale_package_rebuild_required`, `verify_failed_do_not_apply`,
    `active_writer_closed_rebuild_required`, and
    `check_only_already_applied` are not apply states.
18. Default CLI output is operator-readable. Raw JSON belongs in package-local
    artifacts or behind `--json`.
19. Apply records a target-only observer readback and must report
    `unexpected_change_count`.
20. Under WSL, failure to inspect Windows Codex Desktop state is a closed-app
    proof failure. The tool must fail closed unless the operator deliberately
    uses `--force` after an independent check.

## Non-Goals

- No guarantee that Codex Desktop will render every recovered thread unless metadata/sidebar audit also passes.
- No preservation of the **visible transcript** under
  `--dedupe-event-echoes`. Tested 2026-08-03: a rollout with every canonical
  `response_item:message` row intact and every `event_msg` echo removed parses
  cleanly, resumes, and renders **blank** in Codex Desktop. The client displays
  the transcript from the echo records; the canonical records are what is
  replayed to the model. Preserving canonical rows proves the conversation is
  intact on disk, not that anyone can read it. Use `--dedupe-event-echoes` only
  on threads nobody will open again.
- No database repair beyond rollout file replacement.
- No archive/sidebar/title/preview repair; use a separate metadata or
  unarchiver workflow.
- No Codex SQLite log/WAL maintenance.
- No public sanitization of private conversations.
- No remote or cloud mutation.

## Why Byte-For-Byte Matters

The tool does not reinterpret protected messages. It preserves the original JSONL row bytes for protected rows, then proves preservation by SHA-256 in the manifest.
