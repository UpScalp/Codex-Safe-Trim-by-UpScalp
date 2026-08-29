# Contributing

Contributions are welcome if they preserve the Safe Trim Contract.

## Development

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e .
pytest
```

## Pull Request Rules

- Add or update tests for behavior changes.
- Use synthetic fixtures only.
- Do not include real rollout files, backups, logs, screenshots, thread IDs, account names, or private local paths.
- Keep defaults read-only except for explicit `apply` and `restore` commands.
- Preserve byte-for-byte invariants for protected rows.

## Design Bias

Prefer refusal over mutation when evidence is incomplete.
