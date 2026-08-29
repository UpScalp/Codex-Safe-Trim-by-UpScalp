# Data Model

Codex rollout files are newline-delimited JSON records. Codex Safe Trim treats unknown rows conservatively by dropping non-protected rows from candidates and preserving the original backup.

## Protected Rows

Default safe mode protects:

- `response_item` with payload `type=message` and role `user`
- `response_item` with payload `type=message` and role `assistant`
- `response_item` with payload `type=message` and role `developer`, only in `full-context` mode
- `event_msg` with payload `type=user_message`
- `event_msg` with payload `type=agent_message`
- task/error markers: `task_started`, `task_complete`, `error`, `turn_aborted`
- `session_meta`, in every mode — it is the resume-critical first record of the rollout, so it is always retained and kept as the first line of the candidate

`full-context` mode additionally protects developer-role message rows.

## Ballast Rows

Examples of removable rows:

- `response_item:reasoning`
- tool call and tool output rows
- token telemetry
- `turn_context`
- old `compacted` rows
- command output events
- patch output events
- web search output events

## Manifest

The manifest records source, backup, candidate, target label, max line cap, max
byte cap, size deltas, hashes, row-class counts, keep/drop reasons,
candidate-attempt readback, preserved protected-row hashes, checks, and package
status.

`package_status` is the operator decision gate:

- `applyable`: the selected package may proceed to apply after Codex is closed.
- `check_only_already_applied`: do not apply; inspect health/sidebar state only.
- `rebuild_required`: rebuild the package, usually because caps failed.
- `stale_package_rebuild_required`: source changed after package build.
- `verify_failed_do_not_apply`: stop and inspect verification failures.
- `active_writer_closed_rebuild_required`: Codex may still be writing, or the
  tool could not prove the app is closed.

Line cap and byte cap are independent. A package can pass the line cap but fail
the byte cap when retained JSONL rows are large.

## Apply/Restore Proof

After `apply` or `restore`, the command returns a proof object. The proof records
whether the source rollout now equals the intended candidate or backup hash,
whether the resulting JSONL parses, how many lines remain, and how many
protected user/assistant/developer message rows were found after mutation.

After `apply`, the package directory also receives `apply_result.json`. That raw
detail artifact records the target label, source/candidate/backup paths and
hashes, post-apply size/line readback, the target-only observer `before`,
`after`, and `diff`, and the rollback inputs used by the CLI summary.

When metadata audit is requested, the proof also includes the read-only metadata
status so users can distinguish rollout-content recovery from sidebar/title/state
recovery.

## Metadata Audit

Metadata audit reads Codex state databases and global state files when available.
It does not mutate database rows. It reports whether known thread rows exist,
whether archived status is suspicious, whether title or preview values look
corrupt, whether expected title/sandbox values match, whether rollout paths
exist, and whether pinned/root-hint metadata can be observed in global state.

If rollout content is preserved but metadata audit fails, the tool should be
reported as content-preserved with remaining manual metadata/sidebar recovery,
not as complete recovery.
