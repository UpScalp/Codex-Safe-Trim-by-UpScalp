# Compatibility

This project targets local Codex rollout JSONL files produced by recent Codex desktop/CLI builds.

Known assumptions:

- Rollout files are UTF-8 JSONL.
- Thread rollout filenames contain the thread id.
- Codex home defaults to `~/.codex`.
- Process guarding checks Linux `/proc`, macOS `ps`, and Windows `tasklist`.
- Under WSL, the guard also attempts to inspect Windows-side `tasklist.exe` so an open Windows Codex Desktop process can block mutation.
- Metadata audit looks for local Codex SQLite state databases such as `state*.sqlite` and `sqlite/state*.sqlite`; schemas may change across Codex releases.

Windows and macOS support should be treated as experimental until path conventions and Codex Desktop process names are validated in real installations. The guard now fails closed when a platform cannot be inspected unless `--force` is explicitly supplied.

Known limitation: some desktop builds may launch through wrapper process names such as Electron rather than `codex` / `codex.exe`. If the guard cannot identify the running app, close Codex manually before `apply` or `restore`; do not use `--force` unless you have independently confirmed Codex is closed.

Metadata audit is a warning/readback surface, not a public database repair tool.
If rollout content is restored but metadata audit reports suspicious title,
preview, archive state, missing rollout path, or sandbox mismatch, the tool must
not claim complete sidebar recovery.
