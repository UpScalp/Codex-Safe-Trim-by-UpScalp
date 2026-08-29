# Changelog

All notable public changes to Codex Safe Trim are recorded here.

This changelog follows the human-readable structure recommended by Keep a
Changelog and uses SemVer-style version labels.

## [0.2.0] - 2026-08-28

### Added

- `--canonical-window` on `budget-floor` and `build-candidate` (EXPERIMENTAL,
  off by default). This is the most aggressive reduction the tool offers, and it
  is the one to reach for when a thread is slow to *open* rather than slow to
  send.

  A compaction record's `replacement_history` replaces every turn before it:
  those pre-compaction canonical `response_item:message` rows are no longer
  replayed to the model. The visible transcript, meanwhile, is rendered from
  `event_msg:*` echoes, which this mode keeps. So `--canonical-window` drops the
  superseded pre-compaction canonical rows — model-replay duplicates the summary
  already covers — without emptying the displayed transcript.

  Why it is flagged experimental, not recommended:

  - It removes real canonical history from the file. The model keeps its memory
    via the compaction summary plus the live tail, but the raw pre-compaction
    canonical rows are gone.
  - It relies on the latest compaction summary being intact and complete. If it
    is not, the model loses that context.
  - It refuses outright when the thread has never been compacted — with no
    compaction there is nothing superseded, and dropping canonical rows there
    would remove live conversation.
  - It is unproven to the standard the rest of the package holds. Keep the
    backup and confirm the thread still *resumes and renders* before trusting a
    canonical-window trim in a workflow.

  It composes with echo-dedup (the two target different record classes) and is
  recorded in the manifest as its own strategy and `canonical_window` policy
  block, so the applied reduction is always auditable.

### Fixed

- The public-package privacy audit now fails closed when a configured private
  marker file cannot be read, redacts matched private values from its report,
  and excludes `.git` metadata when auditing a clean clone.

### Released

- 0.2.0 is the first tagged release since 0.1.0. It ships the canonical-window
  trim above together with all the work in the development-log entries below —
  the partial echo-dedup policy (2026-08-06) and the earlier 2026-08-03 and
  2026-06-30 changes — none of which had been cut into a release yet.

## Development log - 2026-08-06

### Added

- `EchoDedupPolicy`, plus `--dedupe-echo-classes` and `--dedupe-keep-newest` on
  `budget-floor` and `build-candidate`. Echo-dedup used to be a single boolean,
  so the only expressible option was "drop every echo" — which empties the
  visible transcript. A thread whose protected floor exceeded the failure
  threshold therefore had no acceptable move.

  Dedup is applied per record in file order, so it takes two knobs: which echo
  classes to drop, and how many of the newest to spare. Dropping only
  `event_msg:agent_message` while sparing `event_msg:user_message` is the
  recommended trade — user echoes are a small share of the floor, so keeping
  them costs little and leaves the reader's own prompts visible across the whole
  thread. Canonical `response_item:message` records are never touched by either
  knob, so the model's replay stays complete in every configuration.

  `--dedupe-keep-newest` accepts a count or a percentage:

  ```
  codex-safe-trim budget-floor --thread-id <id> \
      --dedupe-echo-classes event_msg:agent_message \
      --dedupe-keep-newest 70%
  ```

  Applied to three live threads on 2026-08-06, all readable afterwards: a
  25,045-line thread with a 20,093-line floor went to 11,711 lines (failure
  band to watch) on a 90% cut, and two 13,000-line threads cleared pre-failure
  on 30% cuts. Take the smallest cut that clears the band; every dropped echo is
  a reply that stops rendering.

- Manifests now record the policy that was applied — classes, `keep_newest`,
  and `lines_dropped` — rather than a bare boolean, since a partial cut and a
  full one produce very different files.

### Fixed

- `EchoDedupPolicy` is a dataclass and therefore truthy, so the legacy
  `dedupe_event_echoes and ...` guard fired for every echo class and silently
  overrode the policy. Caught in a dry run against a copy: the candidate came
  out with zero of 489 user echoes and zero of 9,322 agent echoes — a completely
  blank transcript, the exact outcome the policy exists to prevent. Both call
  sites now test `is True`.

## Development log - 2026-08-03

### Added

- `--dedupe-event-echoes` on `budget-floor` and `build-candidate`, **off by
  default and not recommended — see the warning below**. Rollouts store each
  turn twice: once as a canonical `response_item:message` record and once as an
  `event_msg` UI echo. Dropping the echoes cut measured protected floors by
  45-49% across nine threads, and every canonical record is retained
  byte-for-byte, so the rollout still parses and still resumes.

  > **WARNING — this flag can make a thread unreadable.** Retaining every
  > canonical record proves the conversation is *intact*, not that the client
  > will *display* it. Verified on 2026-08-03: a deduped rollout kept every
  > canonical message, parsed cleanly and resumed — and the Codex Desktop client
  > rendered the thread **completely blank**, because the client renders from
  > the `event_msg` echoes, not from the canonical records. The data was
  > recoverable only from the pre-trim backup.
  >
  > Use this only on a thread you are willing to lose the display of, and only
  > after testing on an expendable copy. For any thread you still intend to
  > read, leave it off — ordinary Safe Trim reclaims space without this risk.
- `assert_echoes_are_duplicates()` guard. Dedup refuses, before writing a backup
  or candidate, on any rollout holding more echoes than canonical records of the
  same role. In real-world use this caught a thread with 4655
  `event_msg:agent_message` rows against 4653
  `response_item:message:assistant` rows.
- Manifest fields `dedupe_event_echoes` and `echo_dedup_counts`, plus a distinct
  `strategy` value, so an applied package states whether echoes were removed.

### Changed

- Contract invariant 7 now describes echo preservation as the default rather
  than an absolute, and adds invariant 7a for the dedup opt-out and its guard.
- Non-goals now state explicitly that preserving canonical records proves the
  conversation is intact and replayable, not that the desktop client will render
  it. Validate `--dedupe-event-echoes` on an expendable thread first.

### Fixed

- `restore` handling in the operator wrapper no longer reads its manifest by
  sending inline Python through a shell boundary that strips inner quotes. The
  stripped `encoding="utf-8"` argument raised `NameError: name 'utf' is not
  defined` and failed a live rollback. Manifests are parsed natively now.

### Notes

- The flag is off by default and changes no existing behaviour.
- **`--dedupe-event-echoes` removes the visible transcript.** Tested 2026-08-03
  on a real thread: all canonical records retained byte-for-byte, all echoes
  removed, file parses and resumes, and the desktop client renders it blank. The
  client displays from the echo records. Use only on threads nobody will open
  again. The duplication guard and the off-by-default posture are unchanged and
  remain correct; the technique is sound and its cost is now known.

## Development log - 2026-06-30

### Added

- Human-readable default command output with `--json` reserved for raw machine
  output.
- `classify` preflight command and manifest `package_status` gate:
  `applyable`, `check_only_already_applied`, `rebuild_required`,
  `stale_package_rebuild_required`, `verify_failed_do_not_apply`, and
  `active_writer_closed_rebuild_required`.
- Byte-cap checks and candidate-attempt readback so line-count success cannot
  hide overweight JSONL rows.
- Package-local `apply_result.json` with target label, source/candidate/backup
  readback, target-only observer diff, rollback inputs, and
  `unexpected_change_count`.
- WSL fail-closed guard when Windows Codex Desktop process state cannot be
  inspected.

### Changed

- Apply now refuses any package that does not classify as `applyable`.
- Public docs now separate trim apply from sidebar/unarchive repair and Codex
  SQLite log/WAL maintenance.

## [0.1.0] - 2026-06-01

### Added

- Live-incident remediation coverage for stale-source refusal, WSL/Windows Codex process guarding, immediate mutating-command progress output, post-apply proof objects, and read-only metadata/sidebar audit.
- Initial alpha recovery tool.
- Local Codex rollout inspection.
- Backup-first candidate generation.
- Manifest hash verification.
- Explicit `apply` and `restore` commands.
- Process guard for mutation commands.
- Safe mode preserving canonical `user` and `assistant` message rows
  byte-for-byte by default.
- Full-context mode for private local recovery.
- Synthetic fixtures for tests, demos, and issue reports.
- Recovery runbook, Safe Trim Contract, compatibility notes, and data-model
  documentation.
- Security policy, contribution guidance, code of conduct, and public-safe issue
  templates.

### Notes

- This release is not official OpenAI software.
- This release does not fix Codex or bypass context limits.
- This release does not guarantee recovery.
- This release is not a privacy sanitizer for publishing real conversations.
