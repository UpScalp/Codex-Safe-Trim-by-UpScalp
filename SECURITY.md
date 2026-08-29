# Security Policy

Codex Safe Trim works on local Codex conversation files. Those files can contain sensitive data.

## Supported Use

Use this tool only on machines and Codex homes you control. Do not run it on shared systems unless you understand the local file permissions and backup paths.

## Reporting A Vulnerability

Open a private security advisory if the repository host supports it, or email `info@upscalp.app`.

Please do not attach real Codex rollout files to public issues. Use synthetic fixtures or a minimized redacted sample.

## Sensitive Data Rules

Do not publish:

- Real rollout JSONL files.
- Real backups.
- Real manifests from private sessions.
- Screenshots of private conversations.
- Local paths, account names, thread IDs, or tokens from private workspaces.

## Mutation Safety

`apply` and `restore` refuse to run when a Codex process appears active unless `--force` is passed. The safer procedure is to close Codex first.
