from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


SUSPICIOUS_TITLES = {"", "1", "null", "none", "undefined"}


def _sqlite_paths(codex_home: Path) -> list[Path]:
    candidates: list[Path] = []
    for pattern in ("state*.sqlite", "sqlite/state*.sqlite"):
        candidates.extend(codex_home.glob(pattern))
    return sorted(set(candidates))


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [str(row[1]) for row in rows]


def _candidate_tables(conn: sqlite3.Connection) -> list[tuple[str, list[str]]]:
    tables = [
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    ]
    result: list[tuple[str, list[str]]] = []
    for table in tables:
        columns = _table_columns(conn, table)
        lowered = {c.lower() for c in columns}
        has_identity = bool({"id", "thread_id", "threadid", "conversation_id"} & lowered)
        has_metadata = bool({"title", "preview", "archived", "sandbox_policy", "rollout_path"} & lowered)
        if has_identity and has_metadata:
            result.append((table, columns))
    return result


def _row_dict(columns: list[str], row: sqlite3.Row) -> dict[str, Any]:
    return {column: row[column] for column in columns if column in row.keys()}


def _matches_thread(row: dict[str, Any], thread_id: str | None) -> bool:
    if not thread_id:
        return True
    for key in ("id", "thread_id", "threadId", "threadid", "conversation_id"):
        if str(row.get(key, "")) == thread_id:
            return True
    return False


def _read_sqlite_rows(db_path: Path, thread_id: str | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return rows
    try:
        for table, columns in _candidate_tables(conn):
            select_cols = ", ".join(f'"{c}"' for c in columns)
            for row in conn.execute(f'SELECT {select_cols} FROM "{table}"').fetchall():
                data = _row_dict(columns, row)
                if _matches_thread(data, thread_id):
                    data["_db_path"] = str(db_path)
                    data["_table"] = table
                    rows.append(data)
    finally:
        conn.close()
    return rows


def _global_state_files(codex_home: Path) -> list[Path]:
    return [p for p in codex_home.glob("*.json") if p.is_file()]


def _load_global_state(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _extract_thread_list(data: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    for key in keys:
        value = data.get(key)
        if isinstance(value, list):
            return [str(item) for item in value]
        if isinstance(value, dict):
            return [str(item) for item in value.keys()]
    return []


def _extract_thread_mapping(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    for key in keys:
        value = data.get(key)
        if isinstance(value, dict):
            return {str(k): v for k, v in value.items()}
    return {}


def _global_thread_status(data: dict[str, Any], thread_id: str | None) -> dict[str, Any]:
    if not thread_id:
        return {}
    pinned = _extract_thread_list(data, ("pinned-thread-ids", "pinned_thread_ids", "pinnedThreadIds"))
    root_hints = _extract_thread_mapping(data, ("thread-workspace-root-hints", "thread_workspace_root_hints", "threadWorkspaceRootHints"))
    status: dict[str, Any] = {}
    if pinned:
        status["pinned"] = thread_id in pinned
    if root_hints:
        status["has_workspace_root_hint"] = thread_id in root_hints
        if thread_id in root_hints:
            status["workspace_root_hint"] = root_hints[thread_id]
    return status


def _title_suspicious(title: object) -> bool:
    normalized = str(title or "").strip().lower()
    return normalized in SUSPICIOUS_TITLES


def audit_metadata(
    codex_home: Path,
    thread_id: str | None = None,
    expected_title: str | None = None,
    expected_sandbox: str | None = None,
) -> dict[str, Any]:
    codex_home = codex_home.expanduser().resolve()
    rows: list[dict[str, Any]] = []
    for db_path in _sqlite_paths(codex_home):
        rows.extend(_read_sqlite_rows(db_path, thread_id))

    warnings: list[str] = []
    failures: list[str] = []
    for row in rows:
        title = row.get("title")
        preview = row.get("preview")
        label = f"{row.get('_db_path')}:{row.get('_table')}"
        if _title_suspicious(title):
            failures.append(f"suspicious title in {label}: {title!r}")
        if preview is not None and _title_suspicious(preview):
            warnings.append(f"suspicious preview in {label}: {preview!r}")
        if expected_title and str(title or "") != expected_title:
            failures.append(f"title mismatch in {label}: expected {expected_title!r}, got {title!r}")
        archived = row.get("archived")
        if archived not in (None, 0, "0", False):
            failures.append(f"thread appears archived in {label}: {archived!r}")
        rollout_path = row.get("rollout_path") or row.get("rolloutPath")
        if rollout_path and not Path(str(rollout_path)).expanduser().exists():
            warnings.append(f"rollout path from {label} does not exist: {rollout_path}")
        sandbox_policy = row.get("sandbox_policy") or row.get("sandboxPolicy")
        if expected_sandbox and sandbox_policy and expected_sandbox not in str(sandbox_policy):
            warnings.append(
                f"sandbox policy mismatch in {label}: expected contains {expected_sandbox!r}, got {sandbox_policy!r}"
            )

    if thread_id and not rows:
        warnings.append(f"no thread metadata row found for thread_id={thread_id!r}")

    global_state: list[dict[str, Any]] = []
    for path in _global_state_files(codex_home):
        data = _load_global_state(path)
        if data is None:
            continue
        record: dict[str, Any] = {"path": str(path)}
        text = json.dumps(data, sort_keys=True)
        if thread_id:
            record["mentions_thread_id"] = thread_id in text
            record.update(_global_thread_status(data, thread_id))
        global_state.append(record)

    status = "passed" if not failures else "failed"
    return {
        "status": status,
        "codex_home": str(codex_home),
        "thread_id": thread_id,
        "expected_title": expected_title,
        "expected_sandbox": expected_sandbox,
        "sqlite_paths_checked": [str(p) for p in _sqlite_paths(codex_home)],
        "metadata_rows": rows,
        "global_state": global_state,
        "warnings": warnings,
        "failures": failures,
    }
