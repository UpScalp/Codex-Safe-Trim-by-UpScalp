from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import shutil
import time
import uuid

from .inspect import classify, inspect_file
from .model import JsonlRecord, file_sha256, iter_jsonl, write_json

PRESERVE_CLASSES_PREFIX = (
    "response_item:message:user",
    "response_item:message:assistant",
    "event_msg:user_message",
    "event_msg:agent_message",
    "event_msg:task_started",
    "event_msg:task_complete",
    "event_msg:error",
    "event_msg:turn_aborted",
)

DROP_CLASSES_PREFIX = (
    "response_item:reasoning",
    "response_item:function_call",
    "response_item:function_call_output",
    "response_item:custom_tool_call",
    "response_item:custom_tool_call_output",
    "response_item:web_search_call",
    "response_item:tool_search_call",
    "response_item:tool_search_output",
    "event_msg:token_count",
    "event_msg:exec_command_end",
    "event_msg:mcp_tool_call_end",
    "event_msg:patch_apply_end",
    "event_msg:web_search_end",
    "event_msg:agent_reasoning",
    "event_msg:thread_goal_updated",
    "turn_context",
)


"""UI echoes of a conversation turn. Each one duplicates a canonical
`response_item:message:*` record already kept by the trim, so they carry no
unique content and removing them roughly halves the protected floor.

They are still DISPLAY-CRITICAL. Tested 2026-08-03 on a real thread: with every
canonical record retained byte-for-byte and every echo removed, the rollout
parsed and resumed, and Codex Desktop rendered the thread blank. The client
displays the transcript from these records; the canonical records are what is
replayed to the model. "The conversation is preserved" and "the user can still
read it" are different claims.

Only removed when echo-dedup is explicitly requested, and only after the
duplication guard below proves a canonical counterpart exists for each."""
ECHO_CLASS_BY_ROLE = {
    "event_msg:user_message": "response_item:message:user",
    "event_msg:agent_message": "response_item:message:assistant",
}


def _starts(class_name: str, prefixes: tuple[str, ...]) -> bool:
    return any(class_name.startswith(prefix) for prefix in prefixes)


def _record_bytes(records: list[JsonlRecord]) -> int:
    return sum(len(r.raw.encode("utf-8")) + 1 for r in records)


def assert_echoes_are_duplicates(source: Path) -> dict[str, int]:
    """Refuse echo-dedup unless every echo has a canonical counterpart.

    The whole justification for dropping `event_msg:user_message` /
    `event_msg:agent_message` is that they duplicate canonical records. If a
    rollout has more echoes than canonical messages of the same role, dropping
    them would destroy conversation content, so fail loudly instead.
    """
    counts: Counter[str] = Counter()
    for record in iter_jsonl(source):
        if record.parse_error:
            continue
        counts[classify(record)] += 1
    for echo_class, canonical_class in ECHO_CLASS_BY_ROLE.items():
        if counts[echo_class] > counts[canonical_class]:
            raise ValueError(
                f"Refusing echo-dedup on {source.name}: {counts[echo_class]} "
                f"{echo_class} records but only {counts[canonical_class]} "
                f"{canonical_class} records. Echoes are not fully duplicated; "
                "dropping them would lose conversation content."
            )
    return dict(counts)


@dataclass(frozen=True)
class EchoDedupPolicy:
    """Which echo records to drop, and how many of the newest to spare.

    A plain boolean could only say "drop every echo", which empties the visible
    transcript (see the CLI warning). Two knobs make partial dedup expressible:

    `classes`      which echo classes to consider. Dropping only
                   `event_msg:agent_message` and sparing
                   `event_msg:user_message` is usually the better trade: user
                   echoes are a small share of the total, and keeping them
                   leaves the operator's own prompts visible across the whole
                   thread as navigation anchors.
    `keep_newest`  spare this many of the newest matching echoes, dropping the
                   older ones. The recent window keeps rendering; the older
                   span does not.

    Canonical `response_item:message` records are never touched by either knob,
    so the model's replay stays complete regardless.
    """

    classes: frozenset[str] = frozenset(ECHO_CLASS_BY_ROLE)
    keep_newest: int = 0

    @classmethod
    def all_echoes(cls) -> "EchoDedupPolicy":
        return cls()


def resolve_echo_dedup_drop_lines(
    source: Path,
    policy: EchoDedupPolicy | bool | None,
) -> frozenset[int]:
    """Resolve a policy to the concrete set of line numbers to drop.

    Positional, so it cannot be decided per-record in isolation. Returns an
    empty set when dedup is off, which makes every caller a no-op by default.
    """
    if not policy:
        return frozenset()
    if policy is True:
        policy = EchoDedupPolicy.all_echoes()
    assert_echoes_are_duplicates(source)
    matching = [
        r.line_no
        for r in iter_jsonl(source)
        if not r.parse_error and classify(r) in policy.classes
    ]
    if policy.keep_newest > 0:
        matching = matching[: max(0, len(matching) - policy.keep_newest)]
    return frozenset(matching)


def latest_compacted_line_no(source: Path) -> int | None:
    """Line number of the last `compacted` record, or None if the thread has
    never been compacted."""
    return max(
        (r.line_no for r in iter_jsonl(source) if classify(r) == "compacted"),
        default=None,
    )


def resolve_canonical_window_drop_lines(source: Path, enabled: bool) -> frozenset[int]:
    """EXPERIMENTAL. Resolve the canonical-window trim to concrete line numbers.

    A compaction record's `replacement_history` REPLACES every turn before it:
    those turns are no longer replayed to the model. The visible transcript is
    rendered from `event_msg:*` echoes, not from these canonical records, so
    dropping the superseded canonical `response_item:message:*` rows removes
    model-replay duplicates that the summary already covers WITHOUT touching the
    displayed transcript (as long as echoes are kept).

    This is the most aggressive reduction the tool offers and it is unproven to
    the standard the rest of the package holds. It only makes sense when a
    compaction exists; with none, nothing is superseded, so it refuses rather
    than silently dropping live history.

    Off by default. Returns an empty set when disabled.
    """
    if not enabled:
        return frozenset()
    boundary = latest_compacted_line_no(source)
    if boundary is None:
        raise ValueError(
            f"Refusing canonical-window trim on {source.name}: no compaction "
            "record found, so no canonical history has been superseded. There is "
            "nothing safe to drop; dropping canonical messages here would remove "
            "live conversation the model still replays."
        )
    return frozenset(
        r.line_no
        for r in iter_jsonl(source)
        if not r.parse_error
        and classify(r).startswith("response_item:message:")
        and r.line_no < boundary
    )


def _is_protected_for_budget(
    record: JsonlRecord,
    drop_lines: frozenset[int] = frozenset(),
) -> bool:
    class_name = classify(record)
    if record.line_no in drop_lines:
        return False
    return (
        class_name.startswith("response_item:message:")
        or class_name in ECHO_CLASS_BY_ROLE
        or class_name == "compacted"
        # session_meta is the resume-critical first line; never prune it for budget.
        or class_name == "session_meta"
    )


def measure_budget_floor(
    source: Path,
    preserve_developer: bool = False,
    dedupe_event_echoes: bool | EchoDedupPolicy = False,
    canonical_window: bool = False,
) -> dict[str, int | str]:
    """Measure the irreducible candidate budget without copying or mutating the rollout."""
    drop_lines = resolve_echo_dedup_drop_lines(
        source, dedupe_event_echoes
    ) | resolve_canonical_window_drop_lines(source, canonical_window)
    latest_compacted_line = max(
        (r.line_no for r in iter_jsonl(source) if classify(r) == "compacted"),
        default=None,
    )
    protected_lines = 0
    protected_bytes = 0
    parse_errors = 0
    for record in iter_jsonl(source):
        if record.parse_error:
            parse_errors += 1
            continue
        class_name = classify(record)
        if record.line_no in drop_lines:
            continue
        keep = (
            class_name == "session_meta"
            or (class_name == "compacted" and record.line_no == latest_compacted_line)
            or _starts(class_name, PRESERVE_CLASSES_PREFIX)
            or (preserve_developer and class_name == "response_item:message:developer")
        )
        if keep and _is_protected_for_budget(record, drop_lines):
            protected_lines += 1
            protected_bytes += len(record.raw.encode("utf-8")) + 1
    return {
        "source": str(source.resolve()),
        "protected_lines": protected_lines,
        "protected_bytes": protected_bytes,
        "parse_errors": parse_errors,
    }


def _apply_caps(
    keep: list[JsonlRecord],
    max_lines: int,
    max_bytes: int,
    drop_reasons: Counter,
    dedupe_event_echoes: bool = False,
    drop_lines: frozenset[int] = frozenset(),
) -> tuple[list[JsonlRecord], list[dict[str, int | str]]]:
    attempts: list[dict[str, int | str]] = []
    current = sorted(keep, key=lambda r: r.line_no)

    def record_attempt(stage: str, rows: list[JsonlRecord]) -> None:
        attempts.append({
            "stage": stage,
            "candidate_lines": len(rows),
            "candidate_bytes_estimate": _record_bytes(rows),
        })

    record_attempt("initial", current)

    if len(current) > max_lines:
        protected = [r for r in current if _is_protected_for_budget(r, drop_lines)]
        if len(protected) > max_lines:
            raise ValueError(
                f"Protected conversation rows ({len(protected)}) exceed max_lines ({max_lines}). "
                "Refusing to prune canonical visible conversation rows."
            )
        remaining = max_lines - len(protected)
        optional = [r for r in current if r not in protected]
        retained_optional = optional[-remaining:] if remaining > 0 else []
        current = sorted(protected + retained_optional, key=lambda r: r.line_no)
        drop_reasons["cap_pruned_optional_preserved_markers"] += len(optional) - remaining
        record_attempt("line_cap_pruned_optional", current)

    while _record_bytes(current) > max_bytes:
        optional = [r for r in current if not _is_protected_for_budget(r, drop_lines)]
        if not optional:
            record_attempt("byte_cap_unable_to_prune_protected_rows", current)
            break
        drop_count = max(1, len(optional) // 2)
        drop_set = {r.line_no for r in optional[:drop_count]}
        current = [r for r in current if r.line_no not in drop_set]
        drop_reasons["byte_cap_pruned_optional_preserved_markers"] += drop_count
        record_attempt("byte_cap_pruned_optional", current)

    return current, attempts


def choose_records(
    records: list[JsonlRecord],
    max_lines: int,
    max_bytes: int,
    preserve_developer: bool = False,
    dedupe_event_echoes: bool = False,
    drop_lines: frozenset[int] = frozenset(),
    canonical_window: bool = False,
) -> tuple[list[JsonlRecord], dict[str, Any]]:
    latest_compacted_line = max((r.line_no for r in records if classify(r) == "compacted"), default=None)
    canonical_drop_lines: frozenset[int] = frozenset()
    if canonical_window:
        if latest_compacted_line is None:
            raise ValueError(
                "Refusing canonical-window trim: no compaction record found, so "
                "no canonical history has been superseded and nothing is safe to drop."
            )
        canonical_drop_lines = frozenset(
            r.line_no
            for r in records
            if not r.parse_error
            and classify(r).startswith("response_item:message:")
            and r.line_no < latest_compacted_line
        )
    all_drop_lines = drop_lines | canonical_drop_lines
    keep: list[JsonlRecord] = []
    keep_reasons: dict[int, str] = {}
    drop_reasons = Counter()

    for r in records:
        c = classify(r)
        if r.parse_error:
            drop_reasons["malformed_json"] += 1
            continue
        if c == "compacted":
            if r.line_no == latest_compacted_line:
                keep.append(r)
                keep_reasons[r.line_no] = "latest_compacted"
            else:
                drop_reasons["older_compacted"] += 1
            continue
        if c == "response_item:message:developer" and preserve_developer:
            keep.append(r)
            keep_reasons[r.line_no] = c
            continue
        if c == "response_item:message:developer":
            drop_reasons["privacy_default_drop:response_item:message:developer"] += 1
            continue
        if c == "session_meta":
            # Structural resume metadata (id, cwd, cli_version, git) â€” not chat
            # content. Codex refuses to resume a rollout that does not start with
            # session_meta, so always keep it regardless of preserve_developer.
            keep.append(r)
            keep_reasons[r.line_no] = c
            continue
        # Superseded pre-compaction canonical messages (experimental). Checked
        # before the preserve list so it can drop what PRESERVE_CLASSES keeps.
        if r.line_no in canonical_drop_lines:
            drop_reasons["canonical_window:superseded_pre_compaction"] += 1
            continue
        # `is True` matters: an EchoDedupPolicy is truthy, so a bare truthiness
        # test here would drop EVERY echo and silently override the policy's
        # keep_newest / classes. That bug blanked a whole transcript in a dry
        # run. When a policy is supplied, drop_lines is the only authority.
        if r.line_no in drop_lines or (dedupe_event_echoes is True and c in ECHO_CLASS_BY_ROLE):
            drop_reasons[f"echo_dedup:{c}"] += 1
            continue
        if _starts(c, PRESERVE_CLASSES_PREFIX):
            keep.append(r)
            keep_reasons[r.line_no] = c
            continue
        if _starts(c, DROP_CLASSES_PREFIX):
            drop_reasons[c] += 1
            continue
        drop_reasons[f"default_drop:{c}"] += 1

    keep, attempts = _apply_caps(
        keep,
        max_lines=max_lines,
        max_bytes=max_bytes,
        drop_reasons=drop_reasons,
        dedupe_event_echoes=dedupe_event_echoes,
        drop_lines=all_drop_lines,
    )

    return keep, {
        "keep_reasons": Counter(keep_reasons.values()),
        "drop_reasons": drop_reasons,
        "candidate_attempts": attempts,
    }


def build_candidate(
    source: Path,
    out_dir: Path,
    max_lines: int = 15000,
    max_bytes: int = 8_000_000,
    preserve_developer: bool = False,
    backup_root: Path | None = None,
    target_label: str | None = None,
    dedupe_event_echoes: bool | EchoDedupPolicy = False,
    canonical_window: bool = False,
) -> dict[str, Any]:
    source = source.resolve()
    echo_counts = assert_echoes_are_duplicates(source) if dedupe_event_echoes else None
    # Resolve every policy to concrete line numbers up front, so the loop below
    # and the cap pass agree on exactly which records are going.
    echo_drop_lines = resolve_echo_dedup_drop_lines(source, dedupe_event_echoes)
    canonical_drop_lines = resolve_canonical_window_drop_lines(source, canonical_window)
    drop_lines = echo_drop_lines | canonical_drop_lines
    out_dir.mkdir(parents=True, exist_ok=True)
    backup_base = backup_root.resolve() if backup_root else source.parent / "codex-safe-trim-backups"
    backup_dir = backup_base / f"backup-{time.time_ns()}-{uuid.uuid4().hex[:8]}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / source.name
    shutil.copy2(source, backup_path)

    latest_compacted_line = max(
        (r.line_no for r in iter_jsonl(source) if classify(r) == "compacted"),
        default=None,
    )
    keep: list[JsonlRecord] = []
    keep_reasons: dict[int, str] = {}
    drop_reasons = Counter()
    for record in iter_jsonl(source):
        c = classify(record)
        if record.parse_error:
            drop_reasons["malformed_json"] += 1
            continue
        if c == "compacted":
            if record.line_no == latest_compacted_line:
                keep.append(record)
                keep_reasons[record.line_no] = "latest_compacted"
            else:
                drop_reasons["older_compacted"] += 1
            continue
        if c == "response_item:message:developer" and preserve_developer:
            keep.append(record)
            keep_reasons[record.line_no] = c
            continue
        if c == "response_item:message:developer":
            drop_reasons["privacy_default_drop:response_item:message:developer"] += 1
            continue
        if c == "session_meta":
            # Structural resume metadata (id, cwd, cli_version, git) â€” not chat
            # content. Codex refuses to resume a rollout that does not start with
            # session_meta, so always keep it regardless of preserve_developer.
            keep.append(record)
            keep_reasons[record.line_no] = c
            continue
        # Superseded pre-compaction canonical messages (experimental). Checked
        # before the preserve list so it can drop what PRESERVE_CLASSES keeps,
        # and before the echo check so it gets its own reason label.
        if record.line_no in canonical_drop_lines:
            drop_reasons["canonical_window:superseded_pre_compaction"] += 1
            continue
        # `is True` matters: an EchoDedupPolicy is truthy, so a bare truthiness
        # test here would drop EVERY echo and silently override the policy's
        # keep_newest / classes. That bug blanked a whole transcript in a dry
        # run. When a policy is supplied, drop_lines is the only authority.
        if record.line_no in drop_lines or (dedupe_event_echoes is True and c in ECHO_CLASS_BY_ROLE):
            drop_reasons[f"echo_dedup:{c}"] += 1
            continue
        if _starts(c, PRESERVE_CLASSES_PREFIX):
            keep.append(record)
            keep_reasons[record.line_no] = c
            continue
        if _starts(c, DROP_CLASSES_PREFIX):
            drop_reasons[c] += 1
            continue
        drop_reasons[f"default_drop:{c}"] += 1

    kept, attempts = _apply_caps(
        keep,
        max_lines=max_lines,
        max_bytes=max_bytes,
        drop_reasons=drop_reasons,
        dedupe_event_echoes=dedupe_event_echoes,
        drop_lines=drop_lines,
    )
    reason_data = {
        "keep_reasons": Counter(keep_reasons[r.line_no] for r in kept if r.line_no in keep_reasons),
        "drop_reasons": drop_reasons,
        "candidate_attempts": attempts,
    }
    candidate_path = out_dir / f"{source.stem}.candidate.jsonl"
    candidate_path.write_text("\n".join(r.raw for r in kept) + ("\n" if kept else ""), encoding="utf-8")

    before = inspect_file(source)
    after = inspect_file(candidate_path)
    preserved_hashes = {
        str(r.line_no): r.sha256 for r in kept if classify(r).startswith("response_item:message:")
    }
    manifest = {
        "schema_version": 1,
        "created_unix": int(time.time()),
        "strategy": (
            "safe_trim_canonical_window_drop_superseded_canonical"
            if canonical_window
            else "safe_trim_preserve_canonical_messages_drop_event_echoes"
            if dedupe_event_echoes
            else "safe_trim_preserve_canonical_messages_and_visible_events"
        ),
        # Experimental: records whether superseded pre-compaction canonical
        # messages were dropped, and how many. False in the default and
        # echo-dedup strategies, which never touch canonical rows.
        "canonical_window": (
            {"enabled": True, "lines_dropped": len(canonical_drop_lines)}
            if canonical_window
            else False
        ),
        "target_label": target_label or source.name,
        "source": str(source),
        "backup": str(backup_path),
        "backup_root": str(backup_base),
        "candidate": str(candidate_path),
        "max_lines": max_lines,
        "max_bytes": max_bytes,
        "preserve_developer": preserve_developer,
        "preserve_session_meta": True,
        # Record what was actually done, not just that something was. A partial
        # cut and a full one produce very different files and the manifest is
        # the only durable record of which was applied.
        "dedupe_event_echoes": (
            {
                "classes": sorted(dedupe_event_echoes.classes),
                "keep_newest": dedupe_event_echoes.keep_newest,
                "lines_dropped": len(drop_lines),
            }
            if isinstance(dedupe_event_echoes, EchoDedupPolicy)
            else bool(dedupe_event_echoes)
        ),
        "echo_dedup_counts": echo_counts,
        "protected_roles": ["user", "assistant"] + (["developer"] if preserve_developer else []),
        "sizes": {
            "source_bytes": before["bytes"],
            "source_lines": before["lines"],
            "candidate_bytes": after["bytes"],
            "candidate_lines": after["lines"],
            "dropped_lines": before["lines"] - after["lines"],
        },
        "hashes": {
            "source_sha256": before["sha256"],
            "backup_sha256": file_sha256(backup_path),
            "candidate_sha256": after["sha256"],
        },
        "counts_before": before["counts"],
        "counts_candidate": after["counts"],
        "candidate_attempts": reason_data["candidate_attempts"],
        "keep_reasons": dict(sorted(reason_data["keep_reasons"].items())),
        "drop_reasons": dict(sorted(reason_data["drop_reasons"].items())),
        "preserved_response_message_line_hashes": preserved_hashes,
        "checks": {
            "backup_matches_source": before["sha256"] == file_sha256(backup_path),
            "candidate_parse_errors": after["parse_error_count"],
            "candidate_below_line_cap": after["lines"] <= max_lines,
            "candidate_below_byte_cap": after["bytes"] <= max_bytes,
        },
    }
    checks = manifest["checks"]
    manifest["package_status"] = (
        "applyable"
        if checks["backup_matches_source"]
        and checks["candidate_parse_errors"] == 0
        and checks["candidate_below_line_cap"]
        and checks["candidate_below_byte_cap"]
        else "rebuild_required"
    )
    manifest_path = out_dir / "manifest.json"
    manifest["manifest"] = str(manifest_path)
    write_json(manifest_path, manifest)
    return manifest
