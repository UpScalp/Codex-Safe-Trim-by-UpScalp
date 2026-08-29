from __future__ import annotations

import json
import os
import platform
import subprocess
from pathlib import Path


CODEX_EXECUTABLES = {"codex", "codex.exe", "openai codex.exe"}
WINDOWS_TASKLIST_COMMANDS = (
    "tasklist.exe",
    "tasklist",
    "/mnt/c/Windows/System32/tasklist.exe",
    "/mnt/c/Windows/SysWOW64/tasklist.exe",
)
WINDOWS_POWERSHELL_COMMANDS = (
    "powershell.exe",
    "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
)


def _is_codex_process(executable: str, cmdline: str = "") -> bool:
    haystack = f"{executable} {cmdline}".lower()
    if "codex-safe-trim" in haystack:
        return False
    parts = cmdline.split()
    name = Path(executable).name.lower()
    first_arg = Path(parts[0]).name.lower() if parts else ""
    return name in CODEX_EXECUTABLES or first_arg in CODEX_EXECUTABLES


def _linux_codex_processes() -> list[dict[str, str]]:
    proc = Path("/proc")
    if not proc.exists():
        return []
    hits: list[dict[str, str]] = []
    current = os.getpid()
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == current:
            continue
        try:
            cmdline = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "ignore").strip()
            comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if _is_codex_process(comm, cmdline):
            hits.append({"pid": str(pid), "cmdline": cmdline or comm, "source": "linux"})
    return hits


def _darwin_codex_processes() -> list[dict[str, str]]:
    result = subprocess.run(
        ["ps", "-axo", "pid=,comm=,args="],
        check=True,
        capture_output=True,
        text=True,
    )
    hits: list[dict[str, str]] = []
    current = os.getpid()
    for line in result.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 2:
            continue
        pid_text, comm = parts[0], parts[1]
        if not pid_text.isdigit() or int(pid_text) == current:
            continue
        args = parts[2] if len(parts) == 3 else ""
        if _is_codex_process(comm, args):
            hits.append({"pid": pid_text, "cmdline": args or comm, "source": "darwin"})
    return hits


def _parse_windows_tasklist_csv(output: str) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    current = str(os.getpid())
    for line in output.splitlines():
        row = [cell.strip().strip('"') for cell in line.split('","')]
        if len(row) < 2:
            continue
        image_name, pid_text = row[0], row[1]
        if pid_text == current:
            continue
        if _is_codex_process(image_name):
            hits.append({"pid": pid_text, "cmdline": image_name, "source": "windows"})
    return hits


def _windows_codex_processes(command: str = "tasklist") -> list[dict[str, str]]:
    result = subprocess.run(
        [command, "/fo", "csv", "/nh"],
        check=True,
        capture_output=True,
        text=True,
    )
    return _parse_windows_tasklist_csv(result.stdout)


def _parse_windows_powershell_json(output: str) -> list[dict[str, str]]:
    text = output.strip()
    if not text:
        return []
    rows = json.loads(text)
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        return []

    hits: list[dict[str, str]] = []
    current = str(os.getpid())
    for row in rows:
        if not isinstance(row, dict):
            continue
        pid_text = str(row.get("Id", "")).strip()
        if not pid_text or pid_text == current:
            continue
        process_name = str(row.get("ProcessName") or "Codex").strip()
        path = str(row.get("Path") or "").strip()
        executable = process_name if process_name.lower().endswith(".exe") else f"{process_name}.exe"
        cmdline = path or executable
        if _is_codex_process(executable, cmdline):
            hits.append({"pid": pid_text, "cmdline": cmdline, "source": "windows-powershell"})
    return hits


def _windows_codex_processes_from_powershell(command: str = "powershell.exe") -> list[dict[str, str]]:
    script = (
        "$p = Get-Process -Name Codex -ErrorAction SilentlyContinue | "
        "Select-Object Id,ProcessName,Path; "
        "if ($null -eq $p) { '[]' } else { $p | ConvertTo-Json -Compress }"
    )
    result = subprocess.run(
        [command, "-NoProfile", "-Command", script],
        check=True,
        capture_output=True,
        text=True,
    )
    return _parse_windows_powershell_json(result.stdout)


def _is_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        release = platform.uname().release.lower()
    except Exception:
        return False
    return "microsoft" in release or "wsl" in release


def _wsl_windows_codex_processes() -> list[dict[str, str]]:
    errors: list[str] = []
    for command in WINDOWS_TASKLIST_COMMANDS:
        try:
            hits = _windows_codex_processes(command=command)
        except (OSError, subprocess.CalledProcessError) as exc:
            errors.append(f"{command}: {exc}")
            continue
        for hit in hits:
            hit["source"] = "windows-from-wsl"
        return hits
    for command in WINDOWS_POWERSHELL_COMMANDS:
        try:
            hits = _windows_codex_processes_from_powershell(command=command)
        except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
            errors.append(f"{command}: {exc}")
            continue
        for hit in hits:
            hit["source"] = "windows-powershell-from-wsl"
        return hits
    raise RuntimeError(
        "Cannot prove Windows Codex Desktop is closed from WSL. "
        "Close Codex Desktop and rerun from a shell that can execute tasklist.exe or powershell.exe, "
        "or use --force only after an independent closed-app check. "
        "Probe errors: " + "; ".join(errors)
    )


def codex_processes() -> list[dict[str, str]]:
    system = platform.system()
    if system == "Linux":
        hits = _linux_codex_processes()
        if _is_wsl():
            hits.extend(_wsl_windows_codex_processes())
        return hits
    if system == "Darwin":
        return _darwin_codex_processes()
    if system == "Windows":
        return _windows_codex_processes()
    raise RuntimeError(f"Unsupported platform for process guard: {system or 'unknown'}")


def assert_codex_closed(force: bool = False) -> None:
    if force:
        return
    hits = codex_processes()
    if hits:
        sample = "; ".join(
            f"{h.get('source', 'unknown')} pid={h['pid']} cmd={h['cmdline'][:120]}"
            for h in hits[:5]
        )
        raise RuntimeError(
            "Codex appears to be running. Close Codex first before apply/restore, "
            "then rerun the command. Matched processes: " + sample
        )
