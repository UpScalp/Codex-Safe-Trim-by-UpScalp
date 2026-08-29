from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .model import JsonlRecord, file_sha256, iter_jsonl


ROLLOUT_GLOBS = (
    "sessions/**/rollout-*.jsonl",
    "archived_sessions/rollout-*.jsonl",
)


def classify(record: JsonlRecord) -> str:
    data = record.data
    if data is None:
        return "JSON_ERROR"
    typ = data.get("type")
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    if typ == "response_item":
        ptype = payload.get("type", "")
        role = payload.get("role", "")
        return f"response_item:{ptype}:{role}"
    if typ == "event_msg":
        return f"event_msg:{payload.get('type', '')}"
    if typ == "compacted":
        return "compacted"
    if typ == "turn_context":
        return "turn_context"
    return str(typ or "<missing>")


def iter_rollouts(codex_home: Path) -> list[Path]:
    found: list[Path] = []
    for pattern in ROLLOUT_GLOBS:
        found.extend(codex_home.glob(pattern))
    return sorted(
        p for p in set(found)
        if "codex-safe-trim-backups" not in p.parts
        and "safe-trim-backups" not in p.parts
    )


def find_rollout(codex_home: Path, thread_id: str) -> Path:
    matches = [p for p in iter_rollouts(codex_home) if thread_id in p.name]
    if not matches:
        raise FileNotFoundError(f"No rollout JSONL found for thread id {thread_id!r} under {codex_home}")
    matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0]


def inspect_file(path: Path) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    parse_errors: list[int] = []
    line_count = 0
    for record in iter_jsonl(path):
        line_count += 1
        counts[classify(record)] += 1
        if record.parse_error:
            parse_errors.append(record.line_no)
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "lines": line_count,
        "sha256": file_sha256(path),
        "parse_error_count": len(parse_errors),
        "parse_error_lines": parse_errors[:20],
        "counts": dict(sorted(counts.items())),
    }


def inspect_codex_home(codex_home: Path) -> dict[str, Any]:
    rollouts = [inspect_file(p) for p in iter_rollouts(codex_home)]
    rollouts.sort(key=lambda item: item["bytes"], reverse=True)
    return {"codex_home": str(codex_home), "rollout_count": len(rollouts), "rollouts": rollouts}
