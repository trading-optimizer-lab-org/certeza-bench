# Security Policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's private
"Report a vulnerability" button (Security tab) on this repository. Include the
affected version or commit, steps to reproduce and the impact you expect.

We aim to acknowledge reports within 7 days and to publish a fix or a mitigation
as soon as it is verified.

## Scope

In scope:

- The encrypted cloud vault (`nube/`): key handling, AES-256-GCM packaging, `MEM3` keyring, integrity checks.
- Leaks of memory content to places it should not go (plain-text pushes, logs, cloud manifests).
- Secret detection in `mem.py lint` and `plantilla/sincronizar.sh`.
- Hooks and generated files that could run unintended commands.
- The desktop and team web UI (`app/`): Tauri IPC isolation, CSP, Markdown XSS sanitization, and path validation.
- The optional self-hosted team server (`servidor/`) and Git decision gate (`puerta/`): auth, permissions, ETag/412, rate limits, and archive parsing.

Out of scope: vulnerabilities in optional third-party packages (report them upstream),
and issues that need an attacker who already controls your user account.

## Design notes for reviewers

- Local memory lives as plain Markdown, JSONL and SQLite files with no mandatory resident server. Team deployments can optionally self-host `certeza-server` (`servidor/`).
- The cloud copy is encrypted on your machine with a 256-bit key stored in `~/.certeza/nube.json` (wrapped per-client keys in `MEM3`).
  Supported backends (private GitHub Releases, S3/R2 buckets, Google Drive app folder, local synced folders, or mirrors) only see ciphertext.
- `sincronizar.sh` pushes plain text only to GitHub repositories that `gh` confirms are private,
  and only after `mem.py lint --fast` passes.
- Never commit `~/.certeza/` or any `nube.json`. Losing the key means losing access to the cloud copy.
