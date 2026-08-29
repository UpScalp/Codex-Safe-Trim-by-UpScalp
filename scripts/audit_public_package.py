from __future__ import annotations

from pathlib import Path
import argparse
import json
import re


SKIP_DIRS = {
    ".pytest_cache",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    "build",
    "codex-safe-trim-backups",
    "dist",
    ".venv",
}
GENERATED_DIR_SUFFIXES = (".egg-info", ".dist-info")
GENERATED_FILE_SUFFIXES = {".pyc", ".pyo"}
VCS_DIRS = {".git"}
TEXT_EXTENSIONS = {
    "",
    ".cfg",
    ".ini",
    ".json",
    ".jsonl",
    ".md",
    ".py",
    ".toml",
    ".txt",
    ".yml",
    ".yaml",
}
# No specific person, host, or project is named in this file. Detection is
# generic: it flags the *shapes* of private data — a concrete user home
# directory, real rollout thread ids, account handles, long numeric ids, and
# token literals — for any user, on any machine. Naming the specific author,
# their infrastructure, or their other projects here would itself be the leak
# the auditor exists to prevent.
#
# A maintainer who wants to also catch specific private strings (their username,
# host names, sibling-project names) can keep those literals in a file OUTSIDE
# this repository and point CODEX_SAFE_TRIM_PRIVATE_MARKERS at it. One literal
# per line; blank lines and lines starting with '#' are ignored. The file is
# never read from inside the package and is never shipped, so the names stay on
# the maintainer's machine while still gating their own pre-publish audits.
def _load_extra_markers() -> tuple[list[str], bool]:
    import os

    location = os.environ.get("CODEX_SAFE_TRIM_PRIVATE_MARKERS")
    if not location:
        return [], False
    try:
        raw = Path(location).expanduser().read_text(encoding="utf-8")
    except OSError:
        return [], True
    return (
        [
            line.strip()
            for line in raw.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ],
        False,
    )


PRIVATE_MARKERS, PRIVATE_MARKER_LOAD_FAILED = _load_extra_markers()

# Literals inside these patterns are split so this file never matches its own
# rules; a real leak in another file has no such split and is caught.
PRIVATE_PATTERNS = {
    # A concrete user home directory in any of the three environments this tool
    # runs in. Any username trips it, so no name is hardcoded. Documentation
    # placeholders (<user>, $USER, %USERNAME%, USERNAME) are allowed on purpose.
    "private_marker": re.compile(
        r"(?:/ho" + r"me/|/mnt/c/Us" + r"ers/|C:\\Us" + r"ers\\)"
        r"(?!<|\$|%|USER|user\b|you\b|name\b|NAME\b)"
        r"[A-Za-z0-9._-]+"
    ),
    # Real rollout thread ids. Fixtures use "thread-demo" instead.
    "rollout_thread_uuid": re.compile(
        r"\b01[0-9a-f]{6}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"
    ),
    # Account handles and long numeric ids (chat/user identifiers).
    "account_identifier": re.compile(r"\bac" + r"ct_[0-9a-f]{8,}\b"),
    "long_numeric_identifier": re.compile(r"(?<![\w.])\d{9,}(?![\w.])"),
}
TOKEN_PATTERNS = {
    "openai_api_key_like": re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    "github_token_like": re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}"),
    "netlify_token_like": re.compile(r"nfp_[A-Za-z0-9]{20,}"),
    "telegram_bot_token_like": re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"),
    "aws_access_key_like": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "slack_token_like": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    "bearer_literal": re.compile(r"(?i)\bauthorization\s*[:=]\s*['\"]?bearer\s+\S{12,}"),
    "private_key_block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}


def iter_files(root: Path):
    for path in root.rglob("*"):
        rel_parts = path.relative_to(root).parts
        if any(
            part in SKIP_DIRS
            or part in VCS_DIRS
            or part.endswith(GENERATED_DIR_SUFFIXES)
            for part in rel_parts
        ):
            continue
        if path.is_file():
            yield path


def is_text_candidate(path: Path) -> bool:
    return path.suffix in TEXT_EXTENSIONS or path.name in {"LICENSE", "MANIFEST.in"}


def report_path(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def scan(root: Path) -> dict[str, object]:
    root = root.resolve()
    failures: list[dict[str, str]] = []
    if PRIVATE_MARKER_LOAD_FAILED:
        failures.append({
            "file": "<audit-config>",
            "kind": "private_marker_file_unreadable",
            "marker": "CODEX_SAFE_TRIM_PRIVATE_MARKERS is set but unreadable",
        })
    generated_dirs: list[str] = []
    scanned_files = 0
    for path in root.rglob("*"):
        rel_parts = path.relative_to(root).parts
        if any(part in VCS_DIRS for part in rel_parts):
            continue
        if path.is_dir() and (path.name in SKIP_DIRS or path.name.endswith(GENERATED_DIR_SUFFIXES)):
            generated_dirs.append(report_path(path, root))
        if path.is_file() and path.suffix in GENERATED_FILE_SUFFIXES:
            failures.append({
                "file": report_path(path, root),
                "kind": "generated_artifact",
                "marker": "generated bytecode file",
            })
    for path in iter_files(root):
        if not is_text_candidate(path):
            continue
        scanned_files += 1
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = report_path(path, root)
        for marker in PRIVATE_MARKERS:
            match_at = text.find(marker)
            if match_at >= 0:
                line_no = text.count("\n", 0, match_at) + 1
                failures.append({
                    "file": rel,
                    "kind": "private_marker",
                    "marker": f"line {line_no}: configured private marker matched",
                })
        for name, pattern in PRIVATE_PATTERNS.items():
            match = pattern.search(text)
            if match:
                line_no = text.count("\n", 0, match.start()) + 1
                failures.append({
                    "file": rel,
                    "kind": name,
                    "marker": f"line {line_no}: {name} matched",
                })
        for name, pattern in TOKEN_PATTERNS.items():
            if pattern.search(text):
                failures.append({"file": rel, "kind": name, "marker": "token-shaped string"})
    for generated in generated_dirs:
        failures.append({"file": generated, "kind": "generated_artifact", "marker": "generated/cache/build/metadata directory"})
    return {
        "ok": not failures,
        "root": str(root),
        "scanned_files": scanned_files,
        "failures": failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="audit_public_package.py")
    parser.add_argument("--root", default=".", help="Package root to audit")
    args = parser.parse_args(argv)
    result = scan(Path(args.root))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
