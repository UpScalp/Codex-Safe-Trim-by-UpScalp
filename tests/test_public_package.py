from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _copy_clean_package_root(destination: Path) -> Path:
    shutil.copytree(
        ROOT,
        destination,
        ignore=shutil.ignore_patterns(
            "__pycache__",
            "*.pyc",
            "*.pyo",
            ".pytest_cache",
            ".ruff_cache",
            ".mypy_cache",
            "build",
            "codex-safe-trim-backups",
            "dist",
            "*.egg-info",
            "*.dist-info",
        ),
    )
    return destination


def _normal_python_env() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    return env


def test_public_audit_rejects_packaging_metadata(tmp_path: Path) -> None:
    audit = _load_module(ROOT / "scripts" / "audit_public_package.py", "safe_trim_audit_public_package")
    metadata = tmp_path / "src" / "example_package.egg-info"
    metadata.mkdir(parents=True)
    (metadata / "PKG-INFO").write_text("Name: example-package\n", encoding="utf-8")

    result = audit.scan(tmp_path)

    assert result["ok"] is False
    assert result["failures"][0]["kind"] == "generated_artifact"
    assert result["failures"][0]["file"] == "src/example_package.egg-info"


def test_public_audit_rejects_local_backup_output(tmp_path: Path) -> None:
    audit = _load_module(ROOT / "scripts" / "audit_public_package.py", "safe_trim_audit_backup_output")
    backup_output = tmp_path / "fixtures" / "codex-safe-trim-backups" / "backup-demo"
    backup_output.mkdir(parents=True)
    (backup_output / "rollout-demo.jsonl").write_text("{}\n", encoding="utf-8")

    result = audit.scan(tmp_path)

    assert result["ok"] is False
    assert result["failures"][0]["kind"] == "generated_artifact"
    assert result["failures"][0]["file"] == "fixtures/codex-safe-trim-backups"


def test_public_audit_rejects_private_markers_and_token_shapes(tmp_path: Path) -> None:
    audit = _load_module(ROOT / "scripts" / "audit_public_package.py", "safe_trim_audit_private_markers")
    marker_file = tmp_path / "probe.md"
    marker_file.write_text(
        "\n".join([
            "/mnt" + "/c/Users/" + "to" + "nyh",
            "sk-" + ("A" * 24),
            "ghp_" + ("B" * 24),
            "nfp_" + ("C" * 24),
        ]),
        encoding="utf-8",
    )

    result = audit.scan(tmp_path)
    kinds = {failure["kind"] for failure in result["failures"]}

    assert result["ok"] is False
    assert "private_marker" in kinds
    assert "openai_api_key_like" in kinds
    assert "github_token_like" in kinds
    assert "netlify_token_like" in kinds


def test_public_audit_redacts_configured_private_marker(
    tmp_path: Path, monkeypatch,
) -> None:
    private_value = "internal" + "-host-label"
    markers = tmp_path / "markers.txt"
    markers.write_text(private_value + "\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_SAFE_TRIM_PRIVATE_MARKERS", str(markers))
    audit = _load_module(
        ROOT / "scripts" / "audit_public_package.py",
        "safe_trim_audit_configured_private_marker",
    )
    (tmp_path / "probe.md").write_text(private_value + "\n", encoding="utf-8")

    result = audit.scan(tmp_path)
    failure = next(item for item in result["failures"] if item["kind"] == "private_marker")

    assert result["ok"] is False
    assert private_value not in str(failure)
    assert failure["marker"] == "line 1: configured private marker matched"


def test_public_audit_fails_closed_for_unreadable_private_marker_file(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.setenv(
        "CODEX_SAFE_TRIM_PRIVATE_MARKERS",
        str(tmp_path / "missing-markers.txt"),
    )
    audit = _load_module(
        ROOT / "scripts" / "audit_public_package.py",
        "safe_trim_audit_missing_private_marker_file",
    )

    result = audit.scan(tmp_path)

    assert result["ok"] is False
    assert result["failures"][0]["kind"] == "private_marker_file_unreadable"


def test_public_audit_ignores_git_metadata(tmp_path: Path) -> None:
    audit = _load_module(
        ROOT / "scripts" / "audit_public_package.py",
        "safe_trim_audit_git_metadata",
    )
    git_log = tmp_path / ".git" / "logs" / "HEAD"
    git_log.parent.mkdir(parents=True)
    git_log.write_text("synthetic " + "123456" + "789012\n", encoding="utf-8")

    result = audit.scan(tmp_path)

    assert result["ok"] is True


def test_release_candidate_builder_creates_transferable_archive(tmp_path: Path) -> None:
    builder = _load_module(ROOT / "scripts" / "make_release_candidate.py", "safe_trim_make_release_candidate")
    clean_root = _copy_clean_package_root(tmp_path / "source")
    result = builder.create_release_candidate(clean_root, tmp_path / "out", label="unit-test")

    assert result["ok"] is True
    assert Path(result["tree"]).exists()
    assert Path(result["archive"]).exists()
    assert Path(result["manifest"]).exists()
    assert result["archive_sha256"]
    assert not (clean_root / "scripts" / "__pycache__").exists()
    with tarfile.open(Path(result["archive"]), "r:gz") as tar:
        name_list = tar.getnames()
        names = set(name_list)
    assert len(name_list) == len(names)
    assert "codex-safe-trim-unit-test/src/codex_safe_trim/cli.py" in names
    assert "codex-safe-trim-unit-test/RELEASE_CANDIDATE_MANIFEST.json" in names


def test_release_candidate_cli_does_not_create_source_pycache_when_run_normally(tmp_path: Path) -> None:
    clean_root = _copy_clean_package_root(tmp_path / "source")
    result = subprocess.run(
        [
            sys.executable,
            str(clean_root / "scripts" / "make_release_candidate.py"),
            "--root",
            str(clean_root),
            "--out-dir",
            str(tmp_path / "out"),
            "--label",
            "normal-python",
        ],
        check=False,
        env=_normal_python_env(),
        text=True,
        capture_output=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert not (clean_root / "scripts" / "__pycache__").exists()


def test_release_candidate_builder_refuses_overwrite(tmp_path: Path) -> None:
    builder = _load_module(ROOT / "scripts" / "make_release_candidate.py", "safe_trim_make_release_candidate_overwrite")

    clean_root = _copy_clean_package_root(tmp_path / "source")
    out_dir = tmp_path / "out"
    first = builder.create_release_candidate(clean_root, out_dir, label="same-label")
    second = builder.create_release_candidate(clean_root, out_dir, label="same-label")

    assert first["ok"] is True
    assert second["ok"] is False
    assert second["stage"] == "output_exists"


def test_release_candidate_builder_refuses_local_backup_output(tmp_path: Path) -> None:
    builder = _load_module(ROOT / "scripts" / "make_release_candidate.py", "safe_trim_make_release_candidate_backups")
    clean_root = _copy_clean_package_root(tmp_path / "source")
    backup_output = clean_root / "fixtures" / "codex-safe-trim-backups" / "backup-demo"
    backup_output.mkdir(parents=True)
    (backup_output / "rollout-demo.jsonl").write_text("{}\n", encoding="utf-8")

    result = builder.create_release_candidate(clean_root, tmp_path / "out", label="backup-output")

    assert result["ok"] is False
    assert result["stage"] == "public_surface_audit"
    assert result["audit"]["failures"][0]["file"] == "fixtures/codex-safe-trim-backups"
