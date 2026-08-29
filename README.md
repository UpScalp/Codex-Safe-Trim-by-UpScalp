# Codex Safe Trim

Large local Codex rollout files can make long-running conversations slow,
crash-prone, or hard to compact.

Starting a new conversation is not always practical when a thread carries role
setup, project history, recovery context, and other state needed for ongoing
work.

Codex Safe Trim is a backup-first local recovery tool for oversized Codex
rollout files. It builds an inspectable candidate, removes common hidden ballast
such as old tool output, reasoning rows, telemetry, and stale compaction
records, verifies protected rows, and applies changes only through explicit
`apply` or `restore` commands.

Use it with caution. This tool is for private local recovery, not public
sanitization, secret removal, or routine performance tuning.

---

## Use Cases

Use Codex Safe Trim only when all of these are true:

- A local Codex conversation is oversized or compact-failing.
- Ordinary recovery steps are not enough.
- Codex can be closed before making changes.
- The candidate can be inspected and verified before applying.
- The backup will be kept until recovery is confirmed.

Do not use this tool as a casual performance tweak, a public sanitization tool, or a way to preserve every hidden context row. If the source rollout changes after candidate creation, build a fresh candidate.

---

## Quick Start

Inspect local Codex rollout files:

```bash
codex-safe-trim inspect --codex-home ~/.codex
```

Check one target thread:

```bash
codex-safe-trim health --thread-id <thread_id>
```

Build and verify a candidate:

```bash
codex-safe-trim build-candidate --thread-id <thread_id> --out ./candidate
codex-safe-trim classify --manifest ./candidate/manifest.json --check-closed
codex-safe-trim verify --manifest ./candidate/manifest.json
```

Apply only after `classify` says `applyable` and Codex is closed:

```bash
codex-safe-trim apply --manifest ./candidate/manifest.json
```

Restore from the backup recorded in the manifest:

```bash
codex-safe-trim restore \
  --backup <backup-file-from-manifest> \
  --manifest ./candidate/manifest.json
```

Run a read-only metadata audit when sidebar/title/state readback matters:

```bash
codex-safe-trim metadata-audit --thread-id <thread_id> --expected-title "<title>"
codex-safe-trim apply --manifest ./candidate/manifest.json --metadata-audit --thread-id <thread_id> --expected-title "<title>"
```

Use full-context mode only for private local recovery when preserving more session context is more important than minimizing retained metadata:

```bash
codex-safe-trim build-candidate --thread-id <thread_id> --out ./candidate --mode full-context
```

Print machine-readable JSON only when another tool needs it:

```bash
codex-safe-trim classify --manifest ./candidate/manifest.json --json
codex-safe-trim apply --manifest ./candidate/manifest.json --json
```

---

## When A Trim Is Not Enough

An ordinary trim removes ballast — tool output, reasoning rows, telemetry. It
cannot remove conversation. Measure what is left with:

```bash
codex-safe-trim budget-floor --thread-id <thread_id>
```

That is the **protected floor**: the rows the trim will not touch. If the floor
alone is already larger than the size your client copes with, no amount of
ordinary trimming will help, because there is no ballast left to take.

Most of that floor is usually duplication. Rollouts store each turn twice — once
as a canonical `response_item:message` record, and once as an `event_msg` UI
echo. The canonical records are what gets replayed to the model. **The echoes
are what the desktop client draws.**

### Partial echo-dedup

Dropping *every* echo halves the floor and **blanks the visible transcript**.
The rollout still parses, still resumes, and the model still has the whole
conversation — but the client renders an empty thread. That is a real result
from a real thread, not a theoretical risk.

Dropping *some* echoes is the useful operation. Dedup runs per record in file
order, so it takes two knobs:

```bash
codex-safe-trim budget-floor --thread-id <thread_id> \
    --dedupe-echo-classes event_msg:agent_message \
    --dedupe-keep-newest 70%
```

- `--dedupe-echo-classes` — which classes to drop. Dropping only
  `event_msg:agent_message` and sparing `event_msg:user_message` is usually
  right: user echoes are a small share of the floor, so keeping them costs
  little and leaves your own prompts visible across the whole thread as
  navigation anchors.
- `--dedupe-keep-newest` — how many of the newest matching echoes to spare, as a
  count or a percentage. The recent window keeps rendering; the older span does
  not.

Canonical records are never touched by either knob, so the model's replay stays
complete in every configuration.

Measure first, then build with the same flags. **Take the smallest cut that gets
you under your threshold** — every echo dropped is a reply that stops rendering.
In practice a thread only slightly over needs around a 30% cut; one whose floor
is well above the line may need 90%.

Measured on three real threads: a 25,045-line rollout with a 20,093-line floor
came down to 11,711 lines, and two ~13,900-line rollouts to ~11,800. All three
remained readable.

> Dedup refuses to run at all if any echo lacks a canonical counterpart, since
> dropping it would then lose conversation rather than duplication.

### Canonical-window trim (experimental)

Echo-dedup helps when the *echoes* are the bulk of the floor. On a heavily
compacted thread the bulk can instead be old **canonical** messages — the turns
a compaction has already summarised. When a thread is slow to *open* (rather than
slow to send), that superseded history is usually why.

A `compacted` record's `replacement_history` replaces every turn before it, so
those pre-compaction canonical `response_item:message` rows are no longer
replayed to the model. The visible transcript is drawn from the `event_msg`
echoes, which this mode keeps. So `--canonical-window` drops the superseded
pre-compaction canonical rows without emptying the displayed transcript:

```bash
codex-safe-trim build-candidate --thread-id <thread_id> --out ./candidate \
    --canonical-window
```

It is **off by default and experimental** — the most aggressive reduction here:

- It removes real canonical history from the file. The model keeps its memory
  through the compaction summary plus the live tail; the raw pre-compaction rows
  are gone.
- It relies on the latest compaction summary being intact.
- It **refuses to run** on a thread that has never been compacted — with no
  compaction, nothing is superseded and there is nothing safe to drop.

Keep the backup and confirm the thread resumes and renders before trusting it.
It composes with echo-dedup, and the manifest records a `canonical_window` policy
block so the applied reduction is auditable.

---

## Requirements

- Python 3.10 or newer.
- Local filesystem access to the relevant Codex home directory.
- A target thread ID or rollout file to inspect.
- Codex closed before `apply` or `restore`, unless `--force` is deliberately used.
- Enough free disk space for candidate and backup files.

---

## Install

From a local checkout:

```bash
python -m pip install .
codex-safe-trim --version
```

---

## What It Does

- Inspects local Codex rollout JSONL files.
- Builds conservative recovery candidates from oversized conversations.
- Classifies each package before apply as `applyable`,
  `check_only_already_applied`, `rebuild_required`,
  `stale_package_rebuild_required`, `verify_failed_do_not_apply`, or
  `active_writer_closed_rebuild_required`.
- Uses byte and line caps. A candidate that passes line count but exceeds the
  byte cap is rejected for rebuild instead of being treated as safe.
- Prints human-readable operator summaries by default. Raw JSON is preserved in
  package-local artifacts or printed only with `--json`.
- Preserves canonical `user` and `assistant` message rows byte-for-byte by default.
- Preserves canonical `developer` message rows only with `--mode full-context` or `--preserve-developer`.
- Preserves visible user/agent event rows and task/error markers.
- Always preserves the `session_meta` record as the first line of the trimmed rollout. Codex refuses to resume a rollout that does not begin with session metadata, so it is retained in every mode.
- Removes common hidden ballast such as tool outputs, reasoning rows, token telemetry, old compaction rows, and turn context records.
- Reports the **protected floor** — the rows a trim cannot remove — so you can tell an oversized thread from an unfixable one before starting.
- Optionally drops a chosen slice of `event_msg` UI echoes when the floor itself is too large. Off by default. See [When A Trim Is Not Enough](#when-a-trim-is-not-enough); it trades visible transcript for headroom, and the model's replay is unaffected.
- Creates rollback backups before making any changes.
- Produces a manifest with source, backup, candidate, and preserved-row hashes.
- Refuses to make changes while Codex appears to be running unless explicitly forced.
- Fails closed under WSL if Windows Codex Desktop state cannot be inspected.
- Writes an `apply_result.json` artifact after apply with target label, hashes,
  size/line readback, target-only observer readback, rollback inputs, and
  `unexpected_change_count`.
- Restores from a backup created by the tool.

---

## Safety Contract

Codex Safe Trim is built around a narrow recovery contract:

- No changes without a backup.
- No changes while Codex appears to be running unless `--force` is passed.
- Candidate output must be valid JSONL.
- Protected rows must remain byte-for-byte identical.
- Manifest hashes must match the source, backup, and candidate.
- Candidate byte and line caps must pass.
- The package must classify as `applyable` before apply. Rejected, stale,
  already-applied, active-writer, or verify-failed packages must not receive an
  apply command.
- Restore must use the backup recorded in the manifest.
- Stale candidates must be rebuilt instead of applied.

See [docs/safe-trim-contract.md](docs/safe-trim-contract.md) for the full contract.

---

## Limitations

- Does not guarantee that a broken session can be recovered.
- Cannot shrink a thread below its protected floor without dropping echoes, which costs visible transcript. If the canonical conversation alone is too large for your client, this tool has no answer for that.
- Does not repair Codex databases beyond rollout file replacement.
- Does not make private conversations safe to publish.
- Does not remove secrets from preserved user or assistant messages.
- Does not claim broad platform support beyond the tested local scenarios.
- Is not official OpenAI software.

---

## Privacy

Codex rollout files can contain private prompts, local paths, tool outputs, credentials pasted into chat, screenshots, developer context, and project details.

Default safe mode does not preserve `developer` message rows because they can contain workspace policy and pasted context. That default reduces retained metadata, but it can also lose app, sidebar, title, or session context. Use full-context mode only for private local recovery.

The `session_meta` record is always retained, in every mode, because Codex refuses to resume a rollout that does not begin with it. It is structural metadata — session id, `cwd`, `cli_version`, and git info — not chat content, but note that it can include absolute paths and branch names. Inspect it before sharing any candidate.

User and assistant messages are intentionally preserved byte-for-byte. If a secret or personal detail appears in one of those messages, it remains in the candidate.

Before sharing any candidate or manifest, inspect it manually. Do not publish real rollout files, real backups, real manifests, screenshots of private conversations, local paths, account names, thread IDs, tokens, or credentials. Use synthetic fixtures for public issues, demos, and tests.

---

## Failure And Recovery Posture

A successful rollout replacement is not a guarantee of sidebar recovery. If metadata audit is requested and fails, treat the result as content preserved while metadata or sidebar state still needs manual recovery.

Keep the backup path from the manifest until the recovered conversation and sidebar visibility have been checked. If the result is not usable, restore from the recorded backup instead of building another candidate on top of a changed file.

---

## Security

Security reports can be sent to `info@upscalp.app`. Do not attach real Codex rollout files, private backups, raw manifests, credentials, tokens, cookies, local paths, account data, or screenshots of private conversations to public issues.

See [SECURITY.md](SECURITY.md).

---

## Repository Map

| File | Purpose |
|---|---|
| `docs/recovery-runbook.md` | Step-by-step recovery procedure |
| `docs/safe-trim-contract.md` | Safety rules and invariants |
| `docs/data-model.md` | Rollout row and manifest concepts |
| `docs/compatibility.md` | Platform assumptions and compatibility notes |
| `fixtures/` | Synthetic rollout files for tests, demos, and issue reports |
| `CHANGELOG.md` | Package changes |
| `RELEASE_NOTES.md` | Release notes |
| `CONTRIBUTING.md` | Contribution rules |
| `SECURITY.md` | Security reporting |

---

## Verification

The package includes focused tests, CLI smoke checks for safe mode and full-context mode, stale-source refusal coverage, byte-cap rejection coverage, package classification coverage, checks that the tool correctly refuses to run while Codex is open or cannot be proven closed under WSL, metadata/sidebar audit coverage, scans for accidentally retained private data, and package audit scripts. Passing verification confirms the tested behavior. It does not prove recovery for every Codex version, operating system, or local state shape.

Default CLI output is designed for operators. It shows target label, package
path, original and candidate bytes/lines, package classification, apply result,
observer `unexpected_change_count`, raw-detail artifact path, rollback command,
and exact next action. Use `--json` for raw machine output.

For development:

```bash
python -m pip install -e . pytest
python -m pytest -q
python scripts/audit_public_package.py --root .
python scripts/make_release_candidate.py --root . --out-dir /tmp/codex-safe-trim-rc --label local --overwrite
```

---

## License

This tool uses an MIT license. See [LICENSE](LICENSE) for more details.
