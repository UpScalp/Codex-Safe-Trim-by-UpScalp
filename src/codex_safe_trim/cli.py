from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .apply import apply_manifest
from .candidate import (
    ECHO_CLASS_BY_ROLE,
    EchoDedupPolicy,
    build_candidate,
    measure_budget_floor,
    resolve_echo_dedup_drop_lines,
)
from .inspect import find_rollout, inspect_codex_home, inspect_file
from .metadata_audit import audit_metadata
from .process_guard import assert_codex_closed
from .restore import restore_backup
from .verify import classify_manifest, verify_manifest


def print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def print_working(phase: str) -> None:
    print(f"Working... {phase}", flush=True)


def _fmt_size(num: int | None) -> str:
    if num is None:
        return "unknown"
    if num >= 1_000_000:
        return f"{num / 1_000_000:.2f} MB"
    if num >= 1_000:
        return f"{num / 1_000:.1f} KB"
    return f"{num} B"


def _rollback_command(manifest: dict[str, Any]) -> str:
    return f"codex-safe-trim restore --manifest {manifest['manifest']} --backup {manifest['backup']}"


def _print_manifest_summary(manifest: dict[str, Any], label: str = "Package") -> None:
    sizes = manifest.get("sizes", {})
    checks = manifest.get("checks", {})
    status = manifest.get("package_status", "unknown")
    print(f"{label}: {status}")
    print(f"Target label: {manifest.get('target_label', 'unknown')}")
    print(f"Target: {manifest.get('source')}")
    print(f"Package path: {Path(manifest.get('manifest', '.')).parent}")
    print(
        "Original -> candidate: "
        f"{_fmt_size(sizes.get('source_bytes'))} / {sizes.get('source_lines', 'unknown')} lines"
        " -> "
        f"{_fmt_size(sizes.get('candidate_bytes'))} / {sizes.get('candidate_lines', 'unknown')} lines"
    )
    print(
        "Caps: "
        f"lines {'PASS' if checks.get('candidate_below_line_cap') else 'FAIL'}; "
        f"bytes {'PASS' if checks.get('candidate_below_byte_cap') else 'FAIL'}"
    )
    print(f"Raw detail artifact: {manifest.get('manifest')}")
    print(f"Rollback command: {_rollback_command(manifest)}")
    print("Apply result: not run")
    if status == "applyable":
        print("Next action: close Codex, run classify, then apply this single manifest if it still says applyable.")
    elif status == "check_only_already_applied":
        print("Next action: do not apply. Run health/metadata checks only.")
    else:
        print("Next action: do not apply. Rebuild from the current source in a closed-Codex maintenance window.")


def _print_classification(result: dict[str, Any], manifest_path: Path) -> None:
    status = result.get("package_status", "unknown")
    print(f"Package classification: {status}")
    print(f"Manifest: {manifest_path}")
    failures = result.get("failures") or []
    if failures:
        print("Blocking details:")
        for failure in failures:
            print(f"- {failure}")
    if status == "applyable":
        print("Next action: apply this one manifest only after Codex is closed.")
    elif status == "check_only_already_applied":
        print("Next action: do not apply. Confirm content/sidebar state only.")
    elif status in {"rebuild_required", "stale_package_rebuild_required", "active_writer_closed_rebuild_required"}:
        print("Next action: rebuild the package from the current source; do not apply this manifest.")
    else:
        print("Next action: stop and inspect verification failures before rebuilding.")


def _print_apply_summary(result: dict[str, Any]) -> None:
    proof = result.get("proof", {}) if isinstance(result.get("proof"), dict) else {}
    observer = proof.get("target_only_observer", {}) if isinstance(proof.get("target_only_observer"), dict) else {}
    diff = observer.get("diff", {}) if isinstance(observer.get("diff"), dict) else {}
    print("Apply result: SUCCESS" if result.get("applied") else "Apply result: FAILED")
    print(f"Target label: {result.get('target_label', 'unknown')}")
    print(f"Target: {result.get('source')}")
    print(f"Package path: {Path(str(result.get('manifest', '.'))).parent}")
    print(f"Candidate: {result.get('candidate')}")
    print(f"Backup: {result.get('backup')}")
    print(f"After apply: {_fmt_size(proof.get('source_bytes_after'))} / {proof.get('source_lines_after', 'unknown')} lines")
    print(f"Observer unexpected_change_count: {diff.get('unexpected_change_count', 'unknown')}")
    print(f"Raw detail artifact: {result.get('raw_detail_artifact')}")
    print(f"Rollback command: codex-safe-trim restore --manifest {result.get('manifest')} --backup {result.get('backup')}")
    print("Next action: reopen Codex and verify the target thread; if recovery is wrong, close Codex and run rollback.")


def _print_inspect_summary(result: dict[str, Any]) -> None:
    if "rollouts" in result:
        print(f"Codex home: {result.get('codex_home')}")
        print(f"Rollouts found: {result.get('rollout_count')}")
        for item in result.get("rollouts", [])[:10]:
            print(f"- {_fmt_size(item.get('bytes'))} / {item.get('lines')} lines: {item.get('path')}")
        if len(result.get("rollouts", [])) > 10:
            print("Next action: rerun with --json for the full machine-readable list.")
    else:
        print(f"Target: {result.get('path')}")
        print(f"Size: {_fmt_size(result.get('bytes'))} / {result.get('lines')} lines")
        print(f"Parse errors: {result.get('parse_error_count')}")
        print(f"SHA256: {result.get('sha256')}")


def add_codex_home_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--codex-home",
        default=argparse.SUPPRESS,
        help="Codex home directory; accepted before or after the subcommand",
    )


def add_json_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Print raw machine-readable JSON")


def add_echo_dedup_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dedupe-event-echoes",
        action="store_true",
        help=(
            "Drop ALL event_msg:user_message / event_msg:agent_message UI echoes. "
            "Halves the protected floor and refuses to run if any echo lacks a "
            "canonical counterpart. WARNING: this REMOVES THE VISIBLE TRANSCRIPT. "
            "Tested 2026-08-03: the rollout keeps every canonical message, parses, "
            "and resumes, but Codex Desktop renders the thread blank. Prefer the "
            "partial form below, which keeps the thread readable."
        ),
    )
    parser.add_argument(
        "--dedupe-echo-classes",
        default=None,
        metavar="CLASSES",
        help=(
            "Comma-separated echo classes to drop, e.g. 'event_msg:agent_message'. "
            "Dropping agent echoes while sparing event_msg:user_message is usually "
            "the right trade: user echoes are a small share of the floor, and "
            "keeping them leaves your own prompts visible across the whole thread. "
            "Implies partial dedup; combine with --dedupe-keep-newest."
        ),
    )
    parser.add_argument(
        "--dedupe-keep-newest",
        type=str,
        default=None,
        metavar="N|PCT%",
        help=(
            "Spare this many of the NEWEST matching echoes, dropping older ones. "
            "Accepts a count (e.g. 900) or a percentage (e.g. 70%%). The recent "
            "window keeps rendering; the older span does not. Canonical records "
            "are never touched, so the model's replay stays complete either way."
        ),
    )


def add_canonical_window_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--canonical-window",
        action="store_true",
        help=(
            "EXPERIMENTAL. Drop superseded pre-compaction canonical "
            "response_item:message rows. A compaction's replacement_history "
            "already replaces those turns for model replay, and the visible "
            "transcript renders from event_msg echoes (which are kept), so this "
            "removes model-replay duplicates the summary already covers WITHOUT "
            "emptying the transcript. It is the most aggressive reduction the "
            "tool offers and is UNPROVEN to the standard the rest of the package "
            "holds: it removes real canonical history, relies on the compaction "
            "summary being intact, and refuses if the thread has never been "
            "compacted (nothing is superseded). Off by default; keep the backup "
            "and confirm the thread still resumes before trusting it."
        ),
    )


def echo_dedup_from_args(args: argparse.Namespace, source: Path | None = None):
    """Build the echo-dedup argument: False, True, or an EchoDedupPolicy.

    A bare --dedupe-event-echoes stays the legacy all-or-nothing behaviour so
    existing scripts do not silently change meaning. Supplying either partial
    flag switches to a policy.
    """
    classes_raw = getattr(args, "dedupe_echo_classes", None)
    keep_raw = getattr(args, "dedupe_keep_newest", None)
    if classes_raw is None and keep_raw is None:
        return bool(getattr(args, "dedupe_event_echoes", False))

    classes = (
        frozenset(c.strip() for c in classes_raw.split(",") if c.strip())
        if classes_raw
        else frozenset(ECHO_CLASS_BY_ROLE)
    )
    unknown = classes - set(ECHO_CLASS_BY_ROLE)
    if unknown:
        raise SystemExit(
            f"Unknown echo class(es): {', '.join(sorted(unknown))}. "
            f"Valid: {', '.join(sorted(ECHO_CLASS_BY_ROLE))}"
        )

    keep_newest = 0
    if keep_raw:
        raw = keep_raw.strip()
        if raw.endswith("%"):
            if source is None:
                raise SystemExit("--dedupe-keep-newest as a percentage needs a resolved source file")
            pct = float(raw[:-1])
            if not 0 <= pct <= 100:
                raise SystemExit("--dedupe-keep-newest percentage must be between 0 and 100")
            total = len(resolve_echo_dedup_drop_lines(source, EchoDedupPolicy(classes=classes)))
            keep_newest = int(total * pct / 100)
        else:
            keep_newest = int(raw)
    return EchoDedupPolicy(classes=classes, keep_newest=keep_newest)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="codex-safe-trim")
    parser.add_argument("--codex-home", default="~/.codex", help="Codex home directory")
    sub = parser.add_subparsers(dest="command", required=True)

    inspect_p = sub.add_parser("inspect", help="Inspect local Codex rollout JSONL files")
    add_codex_home_arg(inspect_p)
    add_json_arg(inspect_p)
    inspect_p.add_argument("--file", help="Inspect one rollout JSONL file instead of a Codex home")

    health_p = sub.add_parser("health", help="Inspect one thread by id")
    add_codex_home_arg(health_p)
    add_json_arg(health_p)
    health_p.add_argument("--thread-id", required=True)

    floor_p = sub.add_parser("budget-floor", help="Measure protected rows/bytes without creating a backup or candidate")
    add_codex_home_arg(floor_p)
    add_json_arg(floor_p)
    floor_source = floor_p.add_mutually_exclusive_group(required=True)
    floor_source.add_argument("--thread-id")
    floor_source.add_argument("--file")
    floor_p.add_argument("--mode", choices=["safe", "full-context"], default="safe")
    add_echo_dedup_arg(floor_p)
    add_canonical_window_arg(floor_p)

    build_p = sub.add_parser("build-candidate", help="Build a read-only trim candidate and manifest")
    add_codex_home_arg(build_p)
    add_json_arg(build_p)
    build_source = build_p.add_mutually_exclusive_group(required=True)
    build_source.add_argument("--thread-id")
    build_source.add_argument("--file")
    build_p.add_argument("--out", required=True)
    build_p.add_argument("--backup-root", help="Backup directory root; defaults beside the source rollout")
    build_p.add_argument("--max-lines", type=int, default=15000)
    build_p.add_argument("--max-bytes", type=int, default=8_000_000)
    build_p.add_argument("--mode", choices=["safe", "full-context"], default="safe")
    build_p.add_argument("--preserve-developer", action="store_true")
    add_echo_dedup_arg(build_p)
    add_canonical_window_arg(build_p)

    classify_p = sub.add_parser("classify", help="Classify whether a manifest is safe to apply")
    add_json_arg(classify_p)
    classify_p.add_argument("--manifest", required=True)
    classify_p.add_argument("--check-closed", action="store_true", help="Also fail closed if Codex cannot be proven closed")

    verify_p = sub.add_parser("verify", help="Verify a candidate manifest")
    add_json_arg(verify_p)
    verify_p.add_argument("--manifest", required=True)

    metadata_p = sub.add_parser("metadata-audit", help="Read-only audit of Codex thread sidebar/state metadata")
    add_codex_home_arg(metadata_p)
    add_json_arg(metadata_p)
    metadata_p.add_argument("--thread-id")
    metadata_p.add_argument("--expected-title")
    metadata_p.add_argument("--expected-sandbox")

    apply_p = sub.add_parser("apply", help="Apply a verified candidate to the source rollout")
    add_codex_home_arg(apply_p)
    add_json_arg(apply_p)
    apply_p.add_argument("--manifest", required=True)
    apply_p.add_argument("--force", action="store_true")
    apply_p.add_argument("--metadata-audit", action="store_true")
    apply_p.add_argument("--thread-id")
    apply_p.add_argument("--expected-title")
    apply_p.add_argument("--expected-sandbox")

    restore_p = sub.add_parser("restore", help="Restore a source rollout from backup")
    add_codex_home_arg(restore_p)
    add_json_arg(restore_p)
    restore_p.add_argument("--backup", required=True)
    restore_p.add_argument("--target")
    restore_p.add_argument("--manifest")
    restore_p.add_argument("--force", action="store_true")
    restore_p.add_argument("--metadata-audit", action="store_true")
    restore_p.add_argument("--thread-id")
    restore_p.add_argument("--expected-title")
    restore_p.add_argument("--expected-sandbox")

    args = parser.parse_args(argv)
    codex_home = Path(args.codex_home).expanduser()

    try:
        if args.command == "inspect":
            if args.file:
                result = inspect_file(Path(args.file).expanduser())
            else:
                result = inspect_codex_home(codex_home)
            print_json(result) if args.json else _print_inspect_summary(result)
            return 0

        if args.command == "health":
            rollout = find_rollout(codex_home, args.thread_id)
            result = inspect_file(rollout)
            print_json(result) if args.json else _print_inspect_summary(result)
            return 0

        if args.command == "budget-floor":
            source = Path(args.file).expanduser() if args.file else find_rollout(codex_home, args.thread_id)
            result = measure_budget_floor(
                source,
                preserve_developer=args.mode == "full-context",
                dedupe_event_echoes=echo_dedup_from_args(args, source),
                canonical_window=getattr(args, "canonical_window", False),
            )
            print_json(result) if args.json else print(
                f"Protected floor: {result['protected_lines']} lines / {result['protected_bytes']} bytes; "
                f"parse_errors={result['parse_errors']}; source={result['source']}"
            )
            return 0

        if args.command == "build-candidate":
            if args.file:
                source = Path(args.file).expanduser()
            else:
                source = find_rollout(codex_home, args.thread_id)
            preserve_developer = args.preserve_developer or args.mode == "full-context"
            result = build_candidate(
                source,
                Path(args.out).expanduser(),
                max_lines=args.max_lines,
                max_bytes=args.max_bytes,
                preserve_developer=preserve_developer,
                backup_root=Path(args.backup_root).expanduser() if args.backup_root else None,
                target_label=args.thread_id or source.name,
                dedupe_event_echoes=echo_dedup_from_args(args, source),
                canonical_window=getattr(args, "canonical_window", False),
            )
            print_json(result) if args.json else _print_manifest_summary(result, label="Build result")
            return 0

        if args.command == "classify":
            result = classify_manifest(Path(args.manifest).expanduser())
            if args.check_closed and result["package_status"] == "applyable":
                try:
                    assert_codex_closed()
                except RuntimeError as exc:
                    result = {
                        **result,
                        "ok": False,
                        "package_status": "active_writer_closed_rebuild_required",
                        "failures": [str(exc)],
                    }
            print_json(result) if args.json else _print_classification(result, Path(args.manifest).expanduser())
            return 0 if result["package_status"] == "applyable" else 2

        if args.command == "verify":
            result = verify_manifest(Path(args.manifest).expanduser())
            print_json(result) if args.json else _print_classification(result, Path(args.manifest).expanduser())
            return 0 if result["ok"] else 2

        if args.command == "metadata-audit":
            result = audit_metadata(
                codex_home,
                thread_id=args.thread_id,
                expected_title=args.expected_title,
                expected_sandbox=args.expected_sandbox,
            )
            print_json(result) if args.json else print(f"Metadata audit: {result.get('status', result.get('ok', 'unknown'))}")
            return 0

        if args.command == "apply":
            print_working("preflight started")
            result = apply_manifest(
                Path(args.manifest).expanduser(),
                force=args.force,
                metadata_codex_home=codex_home if args.metadata_audit else None,
                metadata_thread_id=args.thread_id,
                expected_title=args.expected_title,
                expected_sandbox=args.expected_sandbox,
            )
            print_json(result) if args.json else _print_apply_summary(result)
            return 0

        if args.command == "restore":
            print_working("preflight started")
            result = restore_backup(
                Path(args.backup).expanduser(),
                target=Path(args.target).expanduser() if args.target else None,
                manifest=Path(args.manifest).expanduser() if args.manifest else None,
                force=args.force,
                metadata_codex_home=codex_home if args.metadata_audit else None,
                metadata_thread_id=args.thread_id,
                expected_title=args.expected_title,
                expected_sandbox=args.expected_sandbox,
            )
            print_json(result) if args.json else print(f"Restore result: {'SUCCESS' if result.get('restored') else 'FAILED'}")
            return 0
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        payload = {"ok": False, "error": str(exc), "hint": "Close Codex, rebuild stale candidates, and verify the manifest before mutation."}
        if getattr(args, "json", False):
            print_json(payload)
        else:
            print("Result: FAILED")
            print(f"Reason: {payload['error']}")
            print(f"Next action: {payload['hint']}")
        return 2

    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
