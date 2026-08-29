from __future__ import annotations

from pathlib import Path
from typing import Any
import json

from .inspect import inspect_file
from .model import file_sha256, read_jsonl


def load_manifest(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_manifest(path: Path) -> dict[str, Any]:
    manifest = load_manifest(path)
    source = Path(manifest["source"])
    backup = Path(manifest["backup"])
    candidate = Path(manifest["candidate"])
    failures: list[str] = []

    for label, p in (("source", source), ("backup", backup), ("candidate", candidate)):
        if not p.exists():
            failures.append(f"{label} missing: {p}")

    if failures:
        return {"ok": False, "package_status": "verify_failed_do_not_apply", "failures": failures}

    hashes = manifest.get("hashes", {})
    for label, p in (("source", source), ("backup", backup), ("candidate", candidate)):
        expected = hashes.get(f"{label}_sha256")
        actual = file_sha256(p)
        if expected != actual:
            failures.append(f"{label} sha256 mismatch: expected {expected}, got {actual}")

    candidate_report = inspect_file(candidate)
    if candidate_report["parse_error_count"]:
        failures.append(f"candidate has {candidate_report['parse_error_count']} parse errors")
    if manifest.get("checks", {}).get("candidate_below_line_cap") is False:
        failures.append("candidate exceeds configured line cap; rebuild with a smaller active window")
    if manifest.get("checks", {}).get("candidate_below_byte_cap") is False:
        failures.append("candidate exceeds configured byte cap; rebuild with a byte-aware active window")

    candidate_records = read_jsonl(candidate)
    candidate_hashes = {r.sha256 for r in candidate_records}
    for line_no, expected_hash in manifest.get("preserved_response_message_line_hashes", {}).items():
        if expected_hash not in candidate_hashes:
            failures.append(f"preserved response message hash missing from candidate for source line {line_no}")

    backup_hash = file_sha256(backup)
    source_hash = file_sha256(source)
    if backup_hash != source_hash:
        failures.append("backup and source differ before apply; rebuild candidate or inspect manual edits")

    status = classify_manifest_state(manifest, failures, source_hash, backup_hash, file_sha256(candidate))
    return {
        "ok": not failures,
        "package_status": status,
        "failures": failures,
        "candidate": candidate_report,
        "protected_response_message_count": len(manifest.get("preserved_response_message_line_hashes", {})),
    }


def classify_manifest_state(
    manifest: dict[str, Any],
    failures: list[str],
    source_hash: str | None = None,
    backup_hash: str | None = None,
    candidate_hash: str | None = None,
) -> str:
    source = Path(manifest["source"])
    backup = Path(manifest["backup"])
    candidate = Path(manifest["candidate"])

    if source_hash is None and source.exists():
        source_hash = file_sha256(source)
    if backup_hash is None and backup.exists():
        backup_hash = file_sha256(backup)
    if candidate_hash is None and candidate.exists():
        candidate_hash = file_sha256(candidate)

    hashes = manifest.get("hashes", {})
    expected_source = hashes.get("source_sha256")
    expected_candidate = hashes.get("candidate_sha256")

    if failures:
        if any("line cap" in item or "byte cap" in item for item in failures):
            return "rebuild_required"
        if source_hash and candidate_hash and source_hash == candidate_hash == expected_candidate:
            return "check_only_already_applied"
        if source_hash and expected_source and source_hash != expected_source:
            return "stale_package_rebuild_required"
        return "verify_failed_do_not_apply"

    checks = manifest.get("checks", {})
    if checks.get("candidate_below_line_cap") is False or checks.get("candidate_below_byte_cap") is False:
        return "rebuild_required"
    if source_hash == candidate_hash == expected_candidate:
        return "check_only_already_applied"
    return "applyable"


def classify_manifest(path: Path) -> dict[str, Any]:
    result = verify_manifest(path)
    return {
        "ok": result["package_status"] == "applyable",
        "package_status": result["package_status"],
        "failures": result["failures"],
        "candidate": result.get("candidate", {}),
    }
