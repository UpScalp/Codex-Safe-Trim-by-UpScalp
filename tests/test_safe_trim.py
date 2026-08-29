from __future__ import annotations

from pathlib import Path
import json
import shutil
import sqlite3
import subprocess
from unittest import mock

from codex_safe_trim import process_guard
from codex_safe_trim.candidate import build_candidate, choose_records, measure_budget_floor
from codex_safe_trim.cli import main as cli_main
from codex_safe_trim.inspect import inspect_file
from codex_safe_trim.metadata_audit import audit_metadata
from codex_safe_trim.model import file_sha256, read_jsonl
from codex_safe_trim.verify import classify_manifest, verify_manifest
from codex_safe_trim.apply import apply_manifest
from codex_safe_trim.restore import restore_backup
from codex_safe_trim.process_guard import (
    _is_codex_process,
    _parse_windows_powershell_json,
    _parse_windows_tasklist_csv,
    _wsl_windows_codex_processes,
    assert_codex_closed,
)


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = PACKAGE_ROOT / "fixtures"


def test_build_candidate_preserves_safe_default_canonical_messages(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    shutil.copy2(FIXTURE_DIR / "synthetic_rollout_large.jsonl", source)
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20)

    result = verify_manifest(Path(manifest["manifest"]))
    assert result["ok"], result
    assert manifest["checks"]["backup_matches_source"] is True
    assert manifest["sizes"]["candidate_lines"] < manifest["sizes"]["source_lines"]
    assert manifest["counts_candidate"]["response_item:message:user"] == 1
    assert manifest["counts_candidate"]["response_item:message:assistant"] == 1
    assert "response_item:message:developer" not in manifest["counts_candidate"]
    assert manifest["drop_reasons"]["privacy_default_drop:response_item:message:developer"] == 1
    # session_meta is resume-critical and must be kept even in safe-default mode.
    assert manifest["counts_candidate"]["session_meta"] == 1
    assert "privacy_default_drop:session_meta" not in manifest["drop_reasons"]
    assert manifest["protected_roles"] == ["user", "assistant"]
    assert manifest["preserve_session_meta"] is True
    assert "response_item:function_call_output:" in manifest["drop_reasons"]
    assert Path(manifest["backup"]).parent.parent == source.parent / "codex-safe-trim-backups"
    assert manifest["package_status"] == "applyable"
    assert manifest["checks"]["candidate_below_byte_cap"] is True
    assert manifest["candidate_attempts"]


def test_full_context_mode_preserves_developer_messages(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    shutil.copy2(FIXTURE_DIR / "synthetic_rollout_large.jsonl", source)
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20, preserve_developer=True)

    result = verify_manifest(Path(manifest["manifest"]))
    assert result["ok"], result
    assert manifest["counts_candidate"]["response_item:message:developer"] == 1
    assert manifest["counts_candidate"]["session_meta"] == 1
    assert manifest["protected_roles"] == ["user", "assistant", "developer"]
    assert manifest["preserve_session_meta"] is True


def _write_rollout_with_session_meta(path: Path) -> dict:
    session_meta = {
        "timestamp": "2026-07-08T00:00:00Z",
        "type": "session_meta",
        "payload": {
            "id": "demo-thread-session-meta",
            "cwd": "/workspace/demo-project",
            "cli_version": "0.99.0",
            "git": {"branch": "main"},
        },
    }
    rows = [
        session_meta,
        {"type": "response_item", "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "dev"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "hello"}]}},
    ]
    # Optional-but-kept ballast (visible markers survive the classify filter but are
    # "optional" for the line/byte caps) so the caps must actually prune. session_meta
    # sits at line 1 — the earliest optional row, exactly where the caps would drop it
    # first if it were not protected as resume-critical.
    for i in range(8):
        rows.append({"type": "event_msg", "payload": {"type": "task_started", "seq": i}})
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return session_meta


def test_session_meta_is_preserved_as_first_line_in_both_trim_paths(tmp_path: Path):
    # session_meta must be the FIRST record of a resumable rollout, and it must survive
    # the safe-default trim (which drops developer messages) as well as the line/byte caps.
    source = tmp_path / "rollout-demo-thread-session-meta.jsonl"
    _write_rollout_with_session_meta(source)

    # Trim path 1: build_candidate (writes the on-disk candidate file).
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=6, max_bytes=1500)
    candidate = read_jsonl(Path(manifest["candidate"]))
    assert candidate[0].data["type"] == "session_meta", "session_meta must be the first line of the trimmed rollout"
    assert candidate[0].data["payload"]["id"] == "demo-thread-session-meta"
    assert candidate[0].data["payload"]["cwd"] == "/workspace/demo-project"
    assert manifest["counts_candidate"]["session_meta"] == 1
    # Developer chat is still dropped by default; only session_meta is exempted.
    assert "response_item:message:developer" not in manifest["counts_candidate"]
    assert manifest["preserve_session_meta"] is True

    # Trim path 2: choose_records (the in-memory selector) in safe-default mode.
    kept, _ = choose_records(read_jsonl(source), max_lines=6, max_bytes=1500, preserve_developer=False)
    assert kept[0].data["type"] == "session_meta"
    assert kept[0].data["payload"]["id"] == "demo-thread-session-meta"
    assert kept[0].data["payload"]["cwd"] == "/workspace/demo-project"
    assert not any(classify_role(r) == "developer" for r in kept)


def classify_role(record) -> str:
    payload = record.data.get("payload", {}) if record.data else {}
    return payload.get("role", "")


def test_candidate_is_valid_jsonl_for_image_and_tool_fixtures(tmp_path: Path):
    for fixture in ["synthetic_rollout_images.jsonl", "synthetic_rollout_tool_output.jsonl"]:
        source = tmp_path / fixture
        shutil.copy2(FIXTURE_DIR / fixture, source)
        manifest = build_candidate(source, tmp_path / fixture.replace(".jsonl", ""), max_lines=20)
        result = verify_manifest(Path(manifest["manifest"]))
        assert result["ok"], result
        assert inspect_file(Path(manifest["candidate"]))["parse_error_count"] == 0


def test_inspect_reports_malformed_and_empty_jsonl(tmp_path: Path):
    malformed = tmp_path / "malformed.jsonl"
    malformed.write_text(
        '{"type":"event_msg","payload":{"type":"user_message"}}\n'
        '{"type":"response_item","payload":{"type":"message","role":"assistant"}\n',
        encoding="utf-8",
    )

    report = inspect_file(malformed)
    assert report["lines"] == 2
    assert report["parse_error_count"] == 1
    assert report["parse_error_lines"] == [2]

    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    empty_report = inspect_file(empty)
    assert empty_report["lines"] == 0
    assert empty_report["parse_error_count"] == 0
    assert empty_report["counts"] == {}


def test_verify_manifest_reports_missing_files(tmp_path: Path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps({
            "source": str(tmp_path / "missing-source.jsonl"),
            "backup": str(tmp_path / "missing-backup.jsonl"),
            "candidate": str(tmp_path / "missing-candidate.jsonl"),
            "hashes": {},
        }),
        encoding="utf-8",
    )

    result = verify_manifest(manifest_path)
    assert result["ok"] is False
    assert any("source missing" in item for item in result["failures"])
    assert any("backup missing" in item for item in result["failures"])
    assert any("candidate missing" in item for item in result["failures"])


def test_verify_manifest_rejects_malformed_candidate(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-source.jsonl"
    backup = tmp_path / "rollout-demo-thread-backup.jsonl"
    candidate = tmp_path / "rollout-demo-thread-candidate.jsonl"
    _write_minimal_rollout(source)
    shutil.copy2(source, backup)
    candidate.write_text('{"type":"response_item","payload":{"type":"message","role":"assistant"}\n', encoding="utf-8")

    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps({
            "source": str(source),
            "backup": str(backup),
            "candidate": str(candidate),
            "hashes": {
                "source_sha256": file_sha256(source),
                "backup_sha256": file_sha256(backup),
                "candidate_sha256": file_sha256(candidate),
            },
            "preserved_response_message_line_hashes": {},
        }),
        encoding="utf-8",
    )

    result = verify_manifest(manifest_path)
    assert result["ok"] is False
    assert "candidate has 1 parse errors" in result["failures"]


def test_apply_and_restore_roundtrip_with_force(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    shutil.copy2(FIXTURE_DIR / "synthetic_rollout_large.jsonl", source)
    original = source.read_text(encoding="utf-8")
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20)
    manifest_path = Path(manifest["manifest"])

    apply_result = apply_manifest(manifest_path, force=True)
    assert apply_result["applied"] is True
    assert source.read_text(encoding="utf-8") != original
    assert Path(apply_result["raw_detail_artifact"]).exists()
    assert apply_result["proof"]["target_only_observer"]["diff"]["unexpected_change_count"] == 0

    restore_result = restore_backup(Path(manifest["backup"]), manifest=manifest_path, force=True)
    assert restore_result["restored"] is True
    assert source.read_text(encoding="utf-8") == original


def test_refuses_to_prune_protected_rows_below_budget(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    protected = []
    for i in range(3):
        protected.append({"type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":str(i)}]}})
    source.write_text("\n".join(json.dumps(r) for r in protected)+"\n", encoding="utf-8")

    try:
        build_candidate(source, tmp_path / "candidate", max_lines=2)
    except ValueError as exc:
        assert "Protected conversation rows" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_exact_protected_line_cap_drops_every_optional_row(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    rows = [
        {"type": "session_meta", "payload": {"id": "demo"}},
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": []}},
        {"type": "event_msg", "payload": {"type": "task_started"}},
    ]
    source.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")

    manifest = build_candidate(source, tmp_path / "candidate", max_lines=2, max_bytes=10_000)

    assert manifest["sizes"]["candidate_lines"] == 2
    assert manifest["checks"]["candidate_below_line_cap"] is True
    assert manifest["drop_reasons"]["cap_pruned_optional_preserved_markers"] == 1


def test_budget_floor_measures_protected_rows_without_writing(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    source.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {"type": "session_meta", "payload": {"id": "demo"}},
                {"type": "response_item", "payload": {"type": "message", "role": "user", "content": []}},
                {"type": "response_item", "payload": {"type": "reasoning", "summary": []}},
            ]
        ) + "\n",
        encoding="utf-8",
    )

    result = measure_budget_floor(source)

    assert result["protected_lines"] == 2
    assert result["protected_bytes"] > 0
    assert result["parse_errors"] == 0
    assert list(tmp_path.iterdir()) == [source]


def test_backup_generation_names_do_not_collide(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    shutil.copy2(FIXTURE_DIR / "synthetic_rollout_large.jsonl", source)
    backup_root = tmp_path / "backups"

    first = build_candidate(source, tmp_path / "candidate-one", max_lines=20, backup_root=backup_root)
    second = build_candidate(source, tmp_path / "candidate-two", max_lines=20, backup_root=backup_root)

    assert first["backup"] != second["backup"]
    assert Path(first["backup"]).exists()
    assert Path(second["backup"]).exists()


def test_apply_and_restore_use_atomic_replace(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    shutil.copy2(FIXTURE_DIR / "synthetic_rollout_large.jsonl", source)
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20)
    manifest_path = Path(manifest["manifest"])

    with mock.patch("codex_safe_trim.apply.os.replace") as replace:
        apply_manifest(manifest_path, force=True)
        replace.assert_called_once()

    with mock.patch("codex_safe_trim.apply.os.replace") as replace:
        restore_backup(Path(manifest["backup"]), manifest=manifest_path, force=True)
        replace.assert_called_once()


def test_process_guard_matches_executables_not_substrings():
    assert _is_codex_process("codex", "codex app-server")
    assert _is_codex_process("Codex.exe", "")
    assert _is_codex_process("OpenAI Codex.exe", "")
    assert not _is_codex_process("python", "/repo/project_notes.md")
    assert not _is_codex_process("codex-safe-trim", "apply --manifest x")


def test_process_guard_requires_force_when_codex_running():
    with mock.patch("codex_safe_trim.process_guard.codex_processes", return_value=[{"pid": "123", "cmdline": "codex app-server"}]):
        try:
            assert_codex_closed()
        except RuntimeError as exc:
            assert "Codex appears to be running" in str(exc)
        else:
            raise AssertionError("expected RuntimeError")
        assert_codex_closed(force=True)


def test_process_guard_linux_path_is_mocked_and_bounded():
    expected = [{"pid": "321", "cmdline": "codex app-server", "source": "linux"}]
    with mock.patch("codex_safe_trim.process_guard.platform.system", return_value="Linux"), \
         mock.patch("codex_safe_trim.process_guard._is_wsl", return_value=False), \
         mock.patch("codex_safe_trim.process_guard._linux_codex_processes", return_value=expected), \
         mock.patch("codex_safe_trim.process_guard._wsl_windows_codex_processes") as windows_probe:
        assert process_guard.codex_processes() == expected
    windows_probe.assert_not_called()


def test_process_guard_parses_windows_tasklist_csv():
    output = (
        '"Codex.exe","123","Console","1","10,000 K"\n'
        '"python.exe","456","Console","1","20,000 K"\n'
        '"OpenAI Codex.exe","789","Console","1","30,000 K"\n'
    )

    hits = _parse_windows_tasklist_csv(output)

    assert hits == [
        {"pid": "123", "cmdline": "Codex.exe", "source": "windows"},
        {"pid": "789", "cmdline": "OpenAI Codex.exe", "source": "windows"},
    ]


def test_process_guard_parses_windows_powershell_json():
    output = (
        '[{"Id":123,"ProcessName":"Codex","Path":"C:\\\\Users\\\\tony\\\\AppData\\\\Local\\\\Codex.exe"},'
        '{"Id":456,"ProcessName":"python","Path":"C:\\\\Python\\\\python.exe"}]'
    )

    hits = _parse_windows_powershell_json(output)

    assert hits == [
        {
            "pid": "123",
            "cmdline": "C:\\Users\\tony\\AppData\\Local\\Codex.exe",
            "source": "windows-powershell",
        },
    ]


def test_process_guard_wsl_uses_absolute_windows_tasklist_when_path_probe_missing():
    calls: list[str] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd[0])
        if cmd[0] in {"tasklist.exe", "tasklist"}:
            raise OSError("not on WSL PATH")
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='"Codex.exe","777","Console","1","10,000 K"\n',
            stderr="",
        )

    with mock.patch("codex_safe_trim.process_guard.subprocess.run", side_effect=fake_run):
        hits = _wsl_windows_codex_processes()

    assert calls[:3] == ["tasklist.exe", "tasklist", "/mnt/c/Windows/System32/tasklist.exe"]
    assert hits == [{"pid": "777", "cmdline": "Codex.exe", "source": "windows-from-wsl"}]


def test_process_guard_wsl_uses_powershell_when_tasklist_probes_missing():
    calls: list[str] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd[0])
        if "tasklist" in cmd[0].lower():
            raise OSError("tasklist unavailable")
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='{"Id":888,"ProcessName":"Codex","Path":"C:\\\\Users\\\\tony\\\\AppData\\\\Local\\\\Codex.exe"}',
            stderr="",
        )

    with mock.patch("codex_safe_trim.process_guard.subprocess.run", side_effect=fake_run):
        hits = _wsl_windows_codex_processes()

    assert calls[-1] == "powershell.exe"
    assert hits == [
        {
            "pid": "888",
            "cmdline": "C:\\Users\\tony\\AppData\\Local\\Codex.exe",
            "source": "windows-powershell-from-wsl",
        },
    ]


def test_process_guard_unsupported_platform_fails_closed():
    with mock.patch("codex_safe_trim.process_guard.platform.system", return_value="Plan9"):
        try:
            process_guard.codex_processes()
        except RuntimeError as exc:
            assert "Unsupported platform" in str(exc)
            assert "Plan9" in str(exc)
        else:
            raise AssertionError("expected RuntimeError")


def _write_minimal_rollout(path: Path) -> None:
    rows = [
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "1\n"}],
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "Recovered content."}],
            },
        },
        {"type": "response_item", "payload": {"type": "function_call_output", "output": "ballast"}},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def _write_state_db(codex_home: Path, thread_id: str, title: str = "1", preview: str = "1") -> None:
    db_dir = codex_home / "sqlite"
    db_dir.mkdir(parents=True, exist_ok=True)
    db_path = db_dir / "state_5.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE threads (id TEXT, title TEXT, preview TEXT, archived INTEGER, sandbox_policy TEXT, rollout_path TEXT)"
        )
        conn.execute(
            "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?)",
            (thread_id, title, preview, 0, '{"type":"read-only"}', str(codex_home / "missing.jsonl")),
        )
        conn.commit()
    finally:
        conn.close()


def _write_global_state(codex_home: Path, thread_id: str) -> None:
    codex_home.mkdir(parents=True, exist_ok=True)
    (codex_home / "global-state.json").write_text(
        json.dumps({
            "pinned-thread-ids": [thread_id],
            "thread-workspace-root-hints": {thread_id: "/tmp/example-workspace"},
        }),
        encoding="utf-8",
    )


def test_apply_refuses_stale_source_and_leaves_source_untouched(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-stale.jsonl"
    shutil.copy2(FIXTURE_DIR / "synthetic_rollout_large.jsonl", source)
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20)
    manifest_path = Path(manifest["manifest"])

    changed = source.read_text(encoding="utf-8") + json.dumps({"type": "event_msg", "payload": {"type": "user_message"}}) + "\n"
    source.write_text(changed, encoding="utf-8")

    try:
        apply_manifest(manifest_path, force=True)
    except RuntimeError as exc:
        assert "Rebuild the candidate" in str(exc)
        assert "source changed" in str(exc) or "source sha256 mismatch" in str(exc)
    else:
        raise AssertionError("expected stale-source RuntimeError")
    assert source.read_text(encoding="utf-8") == changed


def test_classify_manifest_reports_already_applied_without_apply_command(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-applied.jsonl"
    shutil.copy2(FIXTURE_DIR / "synthetic_rollout_large.jsonl", source)
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20)
    shutil.copy2(manifest["candidate"], source)

    result = classify_manifest(Path(manifest["manifest"]))

    assert result["package_status"] == "check_only_already_applied"
    assert result["ok"] is False


def test_byte_cap_failure_marks_package_rebuild_required(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-byte-heavy.jsonl"
    rows = [
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "x" * 5000}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "y" * 5000}]}},
    ]
    source.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")

    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20, max_bytes=1000)
    result = verify_manifest(Path(manifest["manifest"]))

    assert manifest["checks"]["candidate_below_line_cap"] is True
    assert manifest["checks"]["candidate_below_byte_cap"] is False
    assert manifest["package_status"] == "rebuild_required"
    assert result["package_status"] == "rebuild_required"


def test_cli_apply_prints_working_and_friendly_stale_refusal(tmp_path: Path, capsys):
    source = tmp_path / "rollout-demo-thread-cli-stale.jsonl"
    shutil.copy2(FIXTURE_DIR / "synthetic_rollout_large.jsonl", source)
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20)
    source.write_text(source.read_text(encoding="utf-8") + '{"type":"event_msg","payload":{"type":"user_message"}}\n', encoding="utf-8")

    code = cli_main(["apply", "--manifest", manifest["manifest"], "--force"])
    captured = capsys.readouterr().out
    assert code == 2
    assert captured.startswith("Working... preflight started")
    assert "Rebuild the candidate" in captured
    assert "Result: FAILED" in captured


def test_cli_classify_check_closed_reports_active_writer_status(tmp_path: Path, capsys):
    source = tmp_path / "rollout-demo-thread-closed-check.jsonl"
    shutil.copy2(FIXTURE_DIR / "synthetic_rollout_large.jsonl", source)
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20)

    with mock.patch("codex_safe_trim.cli.assert_codex_closed", side_effect=RuntimeError("Codex running")):
        code = cli_main(["classify", "--manifest", manifest["manifest"], "--check-closed"])

    captured = capsys.readouterr().out
    assert code == 2
    assert "active_writer_closed_rebuild_required" in captured
    assert "Codex running" in captured


def test_process_guard_checks_windows_processes_from_wsl():
    with mock.patch("codex_safe_trim.process_guard.platform.system", return_value="Linux"), \
         mock.patch("codex_safe_trim.process_guard._is_wsl", return_value=True), \
         mock.patch("codex_safe_trim.process_guard._linux_codex_processes", return_value=[]), \
         mock.patch("codex_safe_trim.process_guard._wsl_windows_codex_processes", return_value=[{"pid": "456", "cmdline": "Codex.exe", "source": "windows-from-wsl"}]):
        hits = process_guard.codex_processes()
    assert hits == [{"pid": "456", "cmdline": "Codex.exe", "source": "windows-from-wsl"}]


def test_process_guard_refusal_is_actionable():
    with mock.patch("codex_safe_trim.process_guard.codex_processes", return_value=[{"pid": "123", "cmdline": "Codex.exe", "source": "windows-from-wsl"}]):
        try:
            assert_codex_closed()
        except RuntimeError as exc:
            message = str(exc)
            assert "Close Codex first" in message
            assert "Matched processes" in message
            assert "windows-from-wsl" in message
        else:
            raise AssertionError("expected RuntimeError")


def test_metadata_audit_flags_title_one_sidebar_corruption(tmp_path: Path):
    codex_home = tmp_path / "codex-home"
    thread_id = "thread-d2"
    _write_state_db(codex_home, thread_id)

    report = audit_metadata(codex_home, thread_id=thread_id, expected_title="Expected Thread Title", expected_sandbox="workspace-write")
    assert report["status"] == "failed"
    assert any("suspicious title" in item for item in report["failures"])
    assert any("title mismatch" in item for item in report["failures"])
    assert any("sandbox policy mismatch" in item for item in report["warnings"])


def test_apply_can_preserve_rollout_content_but_fail_metadata_audit(tmp_path: Path):
    source = tmp_path / "rollout-thread-d2.jsonl"
    _write_minimal_rollout(source)
    manifest = build_candidate(source, tmp_path / "candidate", max_lines=20)
    codex_home = tmp_path / "codex-home"
    _write_state_db(codex_home, "thread-d2")

    result = apply_manifest(
        Path(manifest["manifest"]),
        force=True,
        metadata_codex_home=codex_home,
        metadata_thread_id="thread-d2",
        expected_title="Expected Thread Title",
        expected_sandbox="workspace-write",
    )

    assert result["applied"] is True
    assert result["proof"]["source_parse_error_count"] == 0
    assert result["proof"]["source_equals_candidate"] is True
    assert result["proof"]["metadata_audit"]["status"] == "failed"
    assert any("suspicious title" in item for item in result["proof"]["metadata_audit"]["failures"])


def test_metadata_audit_reports_global_pinned_and_root_hint(tmp_path: Path):
    codex_home = tmp_path / "codex-home"
    thread_id = "thread-visible"
    _write_state_db(codex_home, thread_id, title="Expected Thread Title", preview="Expected Thread Title")
    _write_global_state(codex_home, thread_id)

    report = audit_metadata(codex_home, thread_id=thread_id, expected_title="Expected Thread Title")

    matching = [item for item in report["global_state"] if item.get("mentions_thread_id")]
    assert matching
    assert matching[0]["pinned"] is True
    assert matching[0]["has_workspace_root_hint"] is True
    assert matching[0]["workspace_root_hint"] == "/tmp/example-workspace"


def test_cli_accepts_codex_home_after_home_dependent_subcommands(tmp_path: Path, capsys):
    codex_home = tmp_path / "codex-home"
    code = cli_main(["metadata-audit", "--codex-home", str(codex_home), "--thread-id", "missing-thread", "--json"])
    captured = capsys.readouterr().out

    assert code == 0
    report = json.loads(captured)
    assert report["codex_home"] == str(codex_home.resolve())
    assert "missing-thread" in captured


def test_wsl_process_guard_fails_closed_when_windows_probe_unavailable():
    with mock.patch("codex_safe_trim.process_guard.platform.system", return_value="Linux"), \
         mock.patch("codex_safe_trim.process_guard._is_wsl", return_value=True), \
         mock.patch("codex_safe_trim.process_guard._linux_codex_processes", return_value=[]), \
         mock.patch("codex_safe_trim.process_guard._windows_codex_processes", side_effect=OSError("tasklist interop down")), \
         mock.patch("codex_safe_trim.process_guard._windows_codex_processes_from_powershell", side_effect=OSError("powershell interop down")):
        try:
            process_guard.codex_processes()
        except RuntimeError as exc:
            assert "Cannot prove Windows Codex Desktop is closed from WSL" in str(exc)
            assert "tasklist interop down" in str(exc)
            assert "powershell interop down" in str(exc)
        else:
            raise AssertionError("expected WSL fail-closed RuntimeError")


def _write_echo_rollout(path: Path, turns: int, orphan_echoes: int = 0) -> None:
    """A rollout where every turn is stored twice: canonical record + UI echo."""
    rows: list[dict] = [{"type": "session_meta", "payload": {"id": "demo"}}]
    for i in range(turns):
        rows.append({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": f"q{i}"}]}})
        rows.append({"type": "event_msg", "payload": {"type": "user_message", "message": f"q{i}"}})
        rows.append({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": f"a{i}"}]}})
        rows.append({"type": "event_msg", "payload": {"type": "agent_message", "message": f"a{i}"}})
    for i in range(orphan_echoes):
        rows.append({"type": "event_msg", "payload": {"type": "agent_message", "message": f"orphan{i}"}})
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_echo_dedup_halves_the_protected_floor(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    _write_echo_rollout(source, turns=10)

    baseline = measure_budget_floor(source)
    deduped = measure_budget_floor(source, dedupe_event_echoes=True)

    # 40 conversation rows + session_meta; the echoes are exactly half of them.
    assert baseline["protected_lines"] == 41
    assert deduped["protected_lines"] == 21
    assert deduped["protected_bytes"] < baseline["protected_bytes"]
    # Measurement must stay read-only.
    assert list(tmp_path.iterdir()) == [source]


def test_echo_dedup_keeps_every_canonical_message(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    _write_echo_rollout(source, turns=10)

    manifest = build_candidate(
        source,
        tmp_path / "candidate",
        max_lines=25,
        preserve_developer=True,
        dedupe_event_echoes=True,
    )

    assert verify_manifest(Path(manifest["manifest"]))["ok"], manifest
    counts = manifest["counts_candidate"]
    # Every canonical message survives; only the duplicated echoes are dropped.
    assert counts["response_item:message:user"] == 10
    assert counts["response_item:message:assistant"] == 10
    assert counts["session_meta"] == 1
    assert "event_msg:user_message" not in counts
    assert "event_msg:agent_message" not in counts
    assert manifest["drop_reasons"]["echo_dedup:event_msg:user_message"] == 10
    assert manifest["drop_reasons"]["echo_dedup:event_msg:agent_message"] == 10
    assert manifest["dedupe_event_echoes"] is True
    assert manifest["strategy"] == "safe_trim_preserve_canonical_messages_drop_event_echoes"
    assert manifest["package_status"] == "applyable"


def test_echo_dedup_is_off_by_default(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    _write_echo_rollout(source, turns=10)

    manifest = build_candidate(source, tmp_path / "candidate", max_lines=100, preserve_developer=True)

    assert manifest["dedupe_event_echoes"] is False
    assert manifest["echo_dedup_counts"] is None
    assert manifest["counts_candidate"]["event_msg:agent_message"] == 10
    assert manifest["strategy"] == "safe_trim_preserve_canonical_messages_and_visible_events"


def test_echo_dedup_refuses_when_echoes_outnumber_canonical_records(tmp_path: Path):
    """The justification for dropping echoes is that they are duplicates.

    A rollout with more echoes than canonical messages breaks that premise, so
    dedup must fail loudly rather than silently discard conversation content.
    """
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    _write_echo_rollout(source, turns=10, orphan_echoes=2)

    for call in (
        lambda: measure_budget_floor(source, dedupe_event_echoes=True),
        lambda: build_candidate(source, tmp_path / "candidate", max_lines=25, dedupe_event_echoes=True),
    ):
        try:
            call()
        except ValueError as exc:
            assert "12 event_msg:agent_message" in str(exc)
            assert "10 response_item:message:assistant" in str(exc)
        else:
            raise AssertionError("echo dedup must refuse when echoes are not fully duplicated")

    # The refusal must happen before anything is written.
    assert list(tmp_path.iterdir()) == [source]


def test_echo_dedup_still_refuses_to_prune_canonical_rows_below_budget(tmp_path: Path):
    """Echo-dedup lowers the floor; it must not become a way to delete messages."""
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    _write_echo_rollout(source, turns=10)

    try:
        build_candidate(source, tmp_path / "candidate", max_lines=5, dedupe_event_echoes=True)
    except ValueError as exc:
        assert "Refusing to prune canonical visible conversation rows" in str(exc)
    else:
        raise AssertionError("caps below the deduped floor must still refuse")


def test_cli_exposes_echo_dedup_on_budget_floor(tmp_path: Path, capsys):
    source = tmp_path / "rollout-demo-thread-demo.jsonl"
    _write_echo_rollout(source, turns=10)

    assert cli_main(["budget-floor", "--file", str(source), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["protected_lines"] == 41

    assert cli_main(["budget-floor", "--file", str(source), "--json", "--dedupe-event-echoes"]) == 0
    assert json.loads(capsys.readouterr().out)["protected_lines"] == 21


def _write_rollout_with_compaction(path: Path) -> None:
    """A rollout with a compaction boundary: pre-compaction canonical + echoes,
    a compacted summary, then a post-compaction live tail. Exercises the
    experimental canonical-window trim."""
    rows = [
        {"type": "session_meta", "payload": {"id": "demo-thread-cw", "cwd": "/workspace/demo", "cli_version": "0.99.0"}},
        # pre-compaction canonical messages (superseded by the compaction)
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "old q1"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "old a1"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "old q2"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "old a2"}]}},
        # pre-compaction display echoes (must survive canonical-window)
        {"type": "event_msg", "payload": {"type": "user_message", "message": "old q1"}},
        {"type": "event_msg", "payload": {"type": "agent_message", "message": "old a1"}},
        {"type": "event_msg", "payload": {"type": "user_message", "message": "old q2"}},
        {"type": "event_msg", "payload": {"type": "agent_message", "message": "old a2"}},
        # the compaction boundary
        {"type": "compacted", "payload": {"replacement_history": [{"role": "assistant", "text": "summary of old turns"}]}},
        # post-compaction canonical (the live tail)
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "new q"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "new a"}]}},
        # post-compaction echoes
        {"type": "event_msg", "payload": {"type": "user_message", "message": "new q"}},
        {"type": "event_msg", "payload": {"type": "agent_message", "message": "new a"}},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_canonical_window_drops_superseded_pre_compaction_canonical(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-cw.jsonl"
    _write_rollout_with_compaction(source)
    manifest = build_candidate(
        source, tmp_path / "cand", max_lines=50, max_bytes=100_000, canonical_window=True
    )
    counts = manifest["counts_candidate"]
    # Pre-compaction canonical dropped (4 rows); post-compaction canonical kept (1 each).
    assert counts.get("response_item:message:user", 0) == 1
    assert counts.get("response_item:message:assistant", 0) == 1
    assert manifest["drop_reasons"]["canonical_window:superseded_pre_compaction"] == 4
    # Display echoes are untouched, so the visible transcript survives in full.
    assert counts.get("event_msg:user_message", 0) == 3
    assert counts.get("event_msg:agent_message", 0) == 3
    # Latest compaction summary and resume-critical session_meta are kept.
    assert counts.get("compacted", 0) == 1
    assert counts.get("session_meta", 0) == 1
    # Manifest records the experimental strategy honestly.
    assert manifest["strategy"] == "safe_trim_canonical_window_drop_superseded_canonical"
    assert manifest["canonical_window"] == {"enabled": True, "lines_dropped": 4}
    # session_meta stays line 1 and the candidate is valid, applyable JSONL.
    candidate = read_jsonl(Path(manifest["candidate"]))
    assert candidate[0].data["type"] == "session_meta"
    assert verify_manifest(Path(manifest["manifest"]))["ok"], manifest
    assert manifest["package_status"] == "applyable"


def test_canonical_window_off_by_default_keeps_all_canonical(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-cw-default.jsonl"
    _write_rollout_with_compaction(source)
    manifest = build_candidate(source, tmp_path / "cand", max_lines=50, max_bytes=100_000)
    counts = manifest["counts_candidate"]
    # Default behaviour is unchanged: every canonical message is preserved.
    assert counts.get("response_item:message:user", 0) == 3
    assert counts.get("response_item:message:assistant", 0) == 3
    assert manifest["canonical_window"] is False
    assert "canonical_window:superseded_pre_compaction" not in manifest["drop_reasons"]


def test_canonical_window_refuses_without_a_compaction(tmp_path: Path):
    # No compaction record => nothing is superseded => refuse rather than drop
    # live canonical history.
    source = tmp_path / "rollout-demo-thread-nocompact.jsonl"
    _write_rollout_with_session_meta(source)
    raised = False
    try:
        build_candidate(source, tmp_path / "cand", canonical_window=True)
    except ValueError as exc:
        raised = True
        assert "no compaction" in str(exc).lower()
    assert raised, "canonical-window must refuse when the thread has never been compacted"


def test_canonical_window_in_memory_selector_matches(tmp_path: Path):
    source = tmp_path / "rollout-demo-thread-cw-mem.jsonl"
    _write_rollout_with_compaction(source)
    kept, info = choose_records(
        read_jsonl(source), max_lines=50, max_bytes=100_000, canonical_window=True
    )
    roles = [
        r.data.get("payload", {}).get("role")
        for r in kept
        if r.data and r.data.get("type") == "response_item"
    ]
    # Only the post-compaction (live-tail) canonical messages remain.
    assert roles == ["user", "assistant"]
    assert kept[0].data["type"] == "session_meta"
    assert info["drop_reasons"]["canonical_window:superseded_pre_compaction"] == 4
