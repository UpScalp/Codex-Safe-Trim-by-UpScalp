# Publication Checklist

Status: not yet published

Codex Safe Trim is advanced local recovery software. Do not publish, tag, push,
upload, or announce this repository until every required gate below is completed
with evidence.

## Current Verification Snapshot

2026-08-29 release-quality validation passed for source syntax, the 53-test
source and clean-candidate suites, clean release-candidate public audit,
duplicate-free and path-safe tar proof, manifest hash verification,
private-marker and credential-shaped string scanning, mocked platform guard
coverage, metadata-audit coverage, and wording-claim review. The configured
private-marker scan was also verified to fail closed when its marker file is
unreadable and to redact matched private values from its report.

Exact artifact paths, final SHA-256 hashes, commands, and command output must be
recorded outside the packaged artifact in the release tracker, QA handoff, or
release evidence note. Do not put the tarball's own final hash in this checklist
because editing this file changes the artifact hash.

This snapshot is evidence for QA review. It is not publication approval.
Independent QA review, release-owner approval, and any platform support claims
that require real Windows/macOS validation remain open.

## Must Pass Before Public Release

- [x] A clean release candidate artifact has been created from intended public
      files only, excluding `.git`, caches, local temp outputs, raw logs,
      backups, private transcripts, screenshots, workspace-specific state, and
      generated test artifacts.
- [x] All final verification is run from the clean release candidate artifact or
      a clean clone, not only from the dirty local development worktree.
- [x] Documented installability is proven from the release artifact, including
      the public install command and public CLI entrypoint readback.
- [x] README states this is alpha advanced local recovery software, not official
      OpenAI software, not a Codex fix, not a context-limit bypass, and not a
      recovery guarantee.
- [x] README and release notes state that publication is gated on this checklist,
      a clean release candidate artifact, QA reassessment, and release-owner
      approval.
- [x] Public package contains no real Codex rollout files, real manifests, real
      backups, raw transcripts, screenshots, production logs, private paths,
      private account names, thread ids, tokens, credentials, API keys, or
      proprietary incident details.
- [x] Public examples and fixtures are synthetic only.
- [x] Default mode preserves user/assistant rows byte-for-byte and drops
      developer/session metadata unless full-context/private recovery mode is
      requested.
- [x] Documentation clearly explains the privacy tradeoff between safe mode and
      full-context mode.
- [x] `apply` and `restore` refuse mutation while Codex appears to be running
      unless `--force` is explicitly passed.
- [x] WSL runs check for Windows Codex Desktop processes as well as Linux/WSL
      processes.
- [x] Mutating commands print immediate progress before expensive preflight work.
- [x] Stale candidates refuse to apply if the source rollout changed after
      candidate build, and the source remains untouched.
- [x] Post-apply and post-restore output includes proof/readback of hashes, JSONL
      parse health, protected-message counts, and metadata audit status when
      requested.
- [x] Metadata/sidebar audit is read-only and warns when content is preserved but
      title/sidebar/state metadata still appears suspicious.
- [x] Docs do not imply that rollout replacement guarantees sidebar/title
      recovery.
- [x] Restore uses the backup recorded in the manifest when a manifest is
      supplied.
- [x] CLI help and command examples match the implemented commands.
- [x] Security contact is present and public-safe.
- [x] License, changelog, contributing guide, code of conduct, security policy,
      issue templates, docs, fixtures, and tests are present.
- [x] Hostile fixtures cover malformed input, stale state, corrupt metadata,
      missing files, oversized files, empty files, privacy-sensitive placeholder
      strings, and unsupported platform/runtime states where relevant.
- [x] Cross-platform support claims are backed by real or mocked tests for
      Linux, WSL with Windows-process guard, and Windows behavior before any
      public support claim is made. Unsupported platforms fail explicitly.
- [x] README, release notes, CLI help, checklist, docs, and examples agree on
      status, limits, non-goals, approval state, and release maturity.
- [x] A wording-claim diff has been reviewed to ensure the package does not
      imply official OpenAI support, guaranteed recovery, context-limit bypass,
      public sanitization, or database repair beyond documented behavior.

## Required Verification Evidence

Record exact command output or artifact paths before release. Evidence must come
from the clean release candidate artifact or a clean clone unless explicitly
marked as a development-only precheck.

- [x] `python -m py_compile src/codex_safe_trim/*.py tests/test_safe_trim.py`
      passes in a clean checkout or temporary copy.
- [x] Focused test suite passes.
- [x] CLI smoke passes for `inspect`, `build-candidate`, `verify`, `apply`,
      `restore`, stale-source apply refusal, and `metadata-audit`.
- [x] Process-guard tests cover Linux/WSL, Windows-from-WSL, and self-match
      avoidance.
- [x] Metadata-audit tests cover suspicious `title=1` / sidebar corruption and
      content-preserved-but-metadata-failed state.
- [x] `git diff --check` passes.
- [x] Private-marker scan passes across README, release notes, changelog, docs,
      src, tests, skills, fixtures, issue templates, and package metadata.
- [x] Credential/secret scan passes across the exact release artifact.
- [x] Wording-claim diff is attached or summarized for README, release notes,
      CLI help, examples, and checklist.
- [ ] QA reassesses the exact 2026-08-29 clean release candidate artifact and
      returns no remaining publication blockers.
- [ ] PO/release owner explicitly approves publication.

## Required QA Handoff Evidence

Before asking QA to reassess publication readiness, include:

- exact release candidate artifact path;
- install command;
- test command;
- privacy/private-marker scan command;
- credential/secret scan command;
- hostile-fixture coverage summary;
- cross-platform support claim and proof level;
- wording-claim diff;
- current checklist state;
- PO/release-owner approval state.

## Release Recommendation

Publish first as an alpha pre-release. Keep the public promise narrow:

- backup-first local recovery;
- manifest-verified candidate and apply/restore flow;
- explicit stale-source refusal;
- closed-Codex mutation guard;
- read-only metadata/sidebar warning;
- synthetic fixtures only.

Do not claim that Codex Safe Trim fixes Codex, guarantees recovery, bypasses
context limits, repairs Codex databases, or sanitizes conversations for public
sharing.
