# Security Policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's private
"Report a vulnerability" button (Security tab) on this repository. Include the
affected version or commit, steps to reproduce and the impact you expect.

We aim to acknowledge reports within 7 days and to publish a fix or a mitigation
as soon as it is verified.

## Scope

In scope:

- The encrypted cloud vault (`nube/`): key handling, AES-256-GCM packaging, integrity checks.
- Leaks of memory content to places it should not go (plain-text pushes, logs, cloud manifests).
- Secret detection in `mem.py lint` and `plantilla/sincronizar.sh`.
- Hooks and generated files that could run unintended commands.

Out of scope: vulnerabilities in optional third-party packages (report them upstream),
and issues that need an attacker who already controls your user account.

## Design notes for reviewers

- Memory lives as local Markdown, JSONL and SQLite files. Nothing runs as a resident server.
- The cloud copy is encrypted on your machine with a 256-bit key stored in `~/.certeza/nube.json`.
  The backend (a private GitHub repository or an S3-compatible bucket) only sees ciphertext.
- `sincronizar.sh` pushes plain text only to GitHub repositories that `gh` confirms are private,
  and only after `mem.py lint --fast` passes.
- Never commit `~/.certeza/` or any `nube.json`. Losing the key means losing access to the cloud copy.
