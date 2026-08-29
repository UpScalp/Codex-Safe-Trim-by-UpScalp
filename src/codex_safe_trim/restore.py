from __future__ import annotations

from pathlib import Path
import json

from .apply import atomic_copy_replace
from .inspect import inspect_file
from .metadata_audit import audit_metadata
from .model import file_sha256
from .process_guard import assert_codex_closed


def restore_backup(
    backup: Path,
    target: Path | None = None,
    manifest: Path | None = None,
    force: bool = False,
    metadata_codex_home: Path | None = None,
    metadata_thread_id: str | None = None,
    expected_title: str | None = None,
    expected_sandbox: str | None = None,
) -> dict[str, object]:
    phases: list[str] = ["preflight_started"]
    assert_codex_closed(force=force)
    phases.append("codex_closed_or_force_confirmed")
    backup = backup.resolve()
    if manifest:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        target = Path(data["source"])
        expected = data.get("hashes", {}).get("backup_sha256")
        if expected and expected != file_sha256(backup):
            raise RuntimeError("Backup hash does not match manifest. Refusing to restore.")
        phases.append("backup_hash_verified")
    if target is None:
        raise ValueError("restore requires --target or --manifest")
    target = target.resolve()
    phases.append("replace_started")
    atomic_copy_replace(backup, target)
    phases.append("replace_completed")

    target_report = inspect_file(target)
    proof: dict[str, object] = {
        "target_sha256_after": file_sha256(target),
        "backup_sha256": file_sha256(backup),
        "target_equals_backup": file_sha256(target) == file_sha256(backup),
        "target_parse_error_count": target_report["parse_error_count"],
        "target_lines_after": target_report["lines"],
    }
    phases.append("post_restore_jsonl_verified")
    if metadata_codex_home:
        proof["metadata_audit"] = audit_metadata(
            metadata_codex_home,
            thread_id=metadata_thread_id,
            expected_title=expected_title,
            expected_sandbox=expected_sandbox,
        )
        phases.append("metadata_audit_completed")
    else:
        proof["metadata_audit"] = {"status": "not_requested"}

    return {"restored": True, "backup": str(backup), "target": str(target), "phases": phases, "proof": proof}
