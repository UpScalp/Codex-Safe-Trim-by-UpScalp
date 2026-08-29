# Codex Safe Trim v0.2.0

**Tag:** `v0.2.0`.

Publication is still gated on `PUBLICATION_CHECKLIST.md`, a clean release
candidate artifact, QA reassessment of the live-incident remediation package,
and release-owner approval.

## New in 0.2.0

- **`--canonical-window` (experimental, off by default)** — drops superseded
  pre-compaction canonical rows while keeping the display echoes, for threads
  that are slow to *open*. It is the most aggressive reduction the tool offers,
  removes real canonical history, and refuses on threads that have never been
  compacted. See the CHANGELOG and `docs/safe-trim-contract.md` invariant 4a.
- First tagged release since 0.1.0, so it also ships the previously-unreleased
  partial echo-dedup policy (`--dedupe-echo-classes` / `--dedupe-keep-newest`)
  and the earlier development-log work.
- The public-package privacy audit now fails closed if a configured private
  marker file is unreadable, redacts matched private values from its report,
  and ignores `.git` metadata in clean-clone audits.

Codex Safe Trim by UpScalp is a backup-first, manifest-verified recovery tool
for oversized local Codex conversations.

Tagline: Trim ballast. Preserve the conversation.

This alpha candidate is for advanced local recovery when a Codex session becomes
too large, slow, or compact-failing. It is not official OpenAI software, does
not fix Codex, does not guarantee recovery, and is not a sanitizer for public
chat dumps.

## What this is

Codex Safe Trim is a local CLI tool that inspects Codex rollout JSONL files,
builds conservative trim candidates, verifies preservation with hashes, and can
apply or restore a candidate only through explicit commands.

The tool is designed around one recovery rule: trim hidden ballast only after a
backup exists and the candidate manifest proves what was preserved.

## Who it is for

Use this release if you need to:

- inspect oversized local Codex rollout files;
- build a conservative recovery candidate from a large conversation;
- preserve canonical user and assistant message rows byte-for-byte by default;
- preserve developer message rows only when maximum local context is needed
  (session metadata is always preserved so the rollout stays resumable);
- verify candidate JSONL and manifest hashes before applying a change;
- restore from the backup recorded in the manifest if recovery fails.

This is an advanced local recovery tool. Do not use it casually as a performance
tweak.

## What is included

This release includes:

- `README.md` - overview, install steps, CLI examples, recovery flow, privacy
  warning, and Safe Trim Contract summary.
- `CHANGELOG.md` - notable public changes by version.
- `src/codex_safe_trim/` - Python CLI and recovery modules.
- `docs/safe-trim-contract.md` - invariants for backups, preserved rows,
  candidate validity, manifest hashes, process guards, apply, and restore.
- `docs/recovery-runbook.md` - step-by-step local recovery procedure.
- `docs/data-model.md` - rollout row and manifest concepts.
- `docs/compatibility.md` - compatibility notes and known platform assumptions.
- `.github/ISSUE_TEMPLATE/` - public-safe issue templates.
- `CONTRIBUTING.md` - contribution rules and local development setup.
- `CODE_OF_CONDUCT.md` - conduct expectations.
- `fixtures/` - synthetic rollout fixtures for tests, demos, and issue reports.
- `tests/` - unit tests for trim, verify, apply, restore, and CLI behavior.
- `SECURITY.md` - reporting path and sensitive-data rules.
- `PUBLICATION_CHECKLIST.md` - release gates that must pass before publication.
- `LICENSE` - MIT license.

## Live-incident hardening

Before any public release, this package was updated to cover a local recovery incident class:

- stale candidates must refuse to apply if the source rollout changed after build;
- WSL runs fail closed if Windows Codex Desktop process state cannot be inspected;
- mutating commands print immediate progress and operator-readable summaries;
- raw JSON is available with `--json` or in package-local artifacts rather than
  dumped by default;
- manifests include byte-cap checks and candidate-attempt readback;
- packages are classified before apply as `applyable`, already-applied,
  rebuild-required, stale, verify-failed, or active-writer/closed-app blocked;
- candidates that pass line count but fail byte cap must be rebuilt, not applied;
- apply/restore return post-mutation proof objects;
- apply writes `apply_result.json` with target-only observer readback and
  `unexpected_change_count`;
- metadata audit can warn when rollout content is preserved but sidebar/title/state metadata remains suspicious.

## Safety model

Codex Safe Trim follows a backup-first contract:

- no mutation without a backup;
- no mutation while Codex appears to be running unless explicitly forced;
- candidate output must be valid JSONL;
- protected rows must remain byte-for-byte identical;
- manifest hashes must match the source, backup, and candidate;
- restore must use the backup recorded in the manifest.

Default safe mode preserves canonical `user` and `assistant` message rows
byte-for-byte. It removes common hidden ballast such as tool outputs, reasoning
rows, token telemetry, old compaction rows, and turn context records.

The `session_meta` record is always preserved and kept as the first line of the
candidate, in every mode, because Codex refuses to resume a rollout that does not
start with session metadata. Developer message rows are preserved only with
`--mode full-context` or `--preserve-developer`.

## Install and quick start

For local development:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e .
pytest
```

Typical recovery flow:

```bash
codex-safe-trim inspect --codex-home ~/.codex
codex-safe-trim health --thread-id <id>
codex-safe-trim build-candidate --thread-id <id> --out ./candidate
codex-safe-trim classify --manifest ./candidate/manifest.json --check-closed
codex-safe-trim verify --manifest ./candidate/manifest.json
codex-safe-trim apply --manifest ./candidate/manifest.json
codex-safe-trim restore --backup <backup-file-from-manifest> --manifest ./candidate/manifest.json
```

Use maximum-context mode only for private local recovery where that extra
context is needed:

```bash
codex-safe-trim build-candidate --thread-id <id> --out ./candidate --mode full-context
```

Mutation happens only through `apply` or `restore`. Candidates are single-use: if the source rollout changes after candidate build, rebuild the candidate before apply.

## Verification status

Before this release candidate, the package passed local syntax compilation,
the focused pytest suite, CLI smoke checks for safe mode and full-context mode,
stale-source refusal coverage, byte-cap rejection coverage, package
classification coverage, mocked WSL/Windows process-guard coverage,
metadata/sidebar audit coverage, private-marker scans on the public branch, and
diff whitespace checks. Final publication still requires completing
`PUBLICATION_CHECKLIST.md` with current evidence and QA/release-owner approval.

The latest recorded source and clean-release-candidate test result was
`53 passed` via the package pytest suite recorded in the current owner evidence.
The current release-quality candidate also verifies source-tree cleanliness
before and after copied-source install smoke, so package metadata generated by
installation cannot silently pollute the transferable source tree. The public
audit and release-candidate builder also reject local `codex-safe-trim-backups`
output so generated recovery backups cannot be silently packaged.

## Known limitations

- This is not official OpenAI software.
- This does not fix Codex or bypass context limits.
- This does not guarantee a broken session can be recovered.
- This does not repair Codex databases beyond rollout file replacement; metadata audit is read-only and warns when sidebar/title state may still need manual recovery.
- This should not be used while Codex is running.
- This is not a privacy sanitizer for publishing real conversations.
- Real rollout files and manifests can contain sensitive data and must be
  reviewed manually before sharing.
- Compatibility should be re-checked when Codex changes its rollout format.

## Privacy warning

Codex rollout files can contain private prompts, local paths, tool outputs,
credentials accidentally pasted into chat, screenshots, and internal policy or
developer context.

Default safe mode is privacy-conscious, but it does not sanitize user or
assistant messages. Those rows are intentionally preserved byte-for-byte. If a
secret or personal detail appears in a preserved message, it remains in the
candidate.

Use synthetic fixtures for public issues, tests, demos, and documentation. Do
not publish real rollout files, real backups, real manifests, screenshots of
private conversations, local paths, account names, thread IDs, or tokens from
private workspaces.

## Support and security

Security reports can be sent to `info@upscalp.app`.

If the public repository supports GitHub Private Vulnerability Reporting or
GitHub Security Advisories, use that private route for sensitive reports.

Do not attach real Codex rollout files to public issues. Use synthetic fixtures
or a minimized redacted sample.
