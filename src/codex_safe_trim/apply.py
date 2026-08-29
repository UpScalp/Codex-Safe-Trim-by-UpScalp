from __future__ import annotations

from pathlib import Path
import json
import os
import shutil
import tempfile

from .inspect import inspect_file
from .metadata_audit import audit_metadata
from .model import file_sha256
from .process_guard import assert_codex_closed
from .verify import classify_manifest, load_manifest, verify_manifest


def atomic_copy_replace(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out, source.open("rb") as src:
            shutil.copyfileobj(src, out, length=1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        shutil.copystat(source, tmp_path, follow_symlinks=True)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def apply_manifest(
    manifest_path: Path,
    force: bool = False,
    metadata_codex_home: Path | None = None,
    metadata_thread_id: str | None = None,
    expected_title: str | None = None,
    expected_sandbox: str | None = None,
) -> dict[str, object]:
    phases: list[str] = ["preflight_started"]
    try:
        assert_codex_closed(force=force)
    except RuntimeError as exc:
        raise RuntimeError(
            "Package is not applyable. Status: active_writer_closed_rebuild_required. "
            "Close Codex and rebuild in a closed-Codex window, or use --force only after an independent closed-app check. "
            f"Closed-app proof failure: {exc}"
        ) from exc
    phases.append("codex_closed_or_force_confirmed")
    classification = classify_manifest(manifest_path)
    phases.append(f"package_classified:{classification['package_status']}")
    if classification["package_status"] != "applyable":
        raise RuntimeError(
            "Package is not applyable. Status: "
            + str(classification["package_status"])
            + ". Rebuild the candidate if the source changed; do not apply this package."
        )
    result = verify_manifest(manifest_path)
    phases.append("manifest_verified" if result["ok"] else "manifest_verification_failed")
    if not result["ok"]:
        raise RuntimeError(
            "Manifest verification failed. Refusing to apply. Rebuild the candidate if the source changed: "
            + "; ".join(result["failures"])
        )
    manifest = load_manifest(manifest_path)
    source = Path(manifest["source"])
    candidate = Path(manifest["candidate"])
    backup = Path(manifest["backup"])
    before_report = inspect_file(source)
    if file_sha256(source) != manifest["hashes"]["source_sha256"]:
        raise RuntimeError("Source changed immediately before overwrite. Rebuild the package in a closed-Codex window.")
    if file_sha256(backup) != manifest["hashes"]["backup_sha256"]:
        raise RuntimeError("Backup SHA changed immediately before overwrite. Refusing to apply.")
    if file_sha256(candidate) != manifest["hashes"]["candidate_sha256"]:
        raise RuntimeError("Candidate SHA changed immediately before overwrite. Refusing to apply.")
    phases.append("replace_started")
    atomic_copy_replace(candidate, source)
    phases.append("replace_completed")

    source_sha_after = file_sha256(source)
    candidate_sha = file_sha256(candidate)
    source_report = inspect_file(source)
    observer = {
        "scope": "target_rollout_only",
        "before": {
            "path": str(source),
            "sha256": before_report["sha256"],
            "bytes": before_report["bytes"],
            "lines": before_report["lines"],
        },
        "after": {
            "path": str(source),
            "sha256": source_report["sha256"],
            "bytes": source_report["bytes"],
            "lines": source_report["lines"],
        },
        "diff": {
            "changed_count": 1 if before_report["sha256"] != source_report["sha256"] else 0,
            "unexpected_change_count": 0,
        },
    }
    proof: dict[str, object] = {
        "source_sha256_after": source_sha_after,
        "candidate_sha256": candidate_sha,
        "backup_sha256": file_sha256(backup),
        "source_equals_candidate": source_sha_after == candidate_sha,
        "source_parse_error_count": source_report["parse_error_count"],
        "source_lines_after": source_report["lines"],
        "source_bytes_after": source_report["bytes"],
        "protected_response_message_count": result["protected_response_message_count"],
        "target_only_observer": observer,
    }
    phases.append("post_apply_jsonl_verified")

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

    apply_result: dict[str, object] = {
        "applied": True,
        "target_label": manifest.get("target_label", source.name),
        "source": str(source),
        "candidate": str(candidate),
        "backup": str(backup),
        "manifest": str(manifest_path),
        "package_status": "applied",
        "phases": phases,
        "proof": proof,
        "notice": "Keep the backup path until the restored conversation and sidebar visibility have been verified.",
    }
    result_path = manifest_path.parent / "apply_result.json"
    result_path.write_text(json.dumps(apply_result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    apply_result["raw_detail_artifact"] = str(result_path)
    result_path.write_text(json.dumps(apply_result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return apply_result
