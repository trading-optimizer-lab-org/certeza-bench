# certeza

**English** · [Español](docs/i18n/README.es.md) · [中文](docs/i18n/README.zh.md) · [हिन्दी](docs/i18n/README.hi.md) · [Português](docs/i18n/README.pt.md) · [Français](docs/i18n/README.fr.md) · [Deutsch](docs/i18n/README.de.md) · [日本語](docs/i18n/README.ja.md) · [한국어](docs/i18n/README.ko.md) · [Русский](docs/i18n/README.ru.md) · [العربية](docs/i18n/README.ar.md)

Local-first memory for AI agents in plain Markdown, JSONL and SQLite FTS5 — **0 mandatory dependencies, 0 resident servers, and verifiable abstention instead of hallucination.**
Unlike Mem0 (FastAPI + Postgres/pgvector + Neo4j) or Zep/Graphiti (graph server/cloud), `certeza` runs from one Python stdlib file inside your project, keeps agent boot under 12 KB, and says *"not found"* when your memory does not hold the answer.

- **Plain files you can read and diff:** Markdown for state, lessons and notes, JSONL for decisions, a local SQLite FTS5 index that can be rebuilt at any time.
- **0 mandatory dependencies & 0 resident servers:** runs on Python 3.10+ stdlib via short CLI commands, agent hooks, or a local MCP `stdio` server.
- **Abstention-first retrieval:** 91.3% no-deception rate on 345 hard traps (`evaluar.py --duro`); if no passage links what you asked, `ask` abstains instead of guessing.
- **Optional E2EE cloud & desktop app:** `MEM3` AES-256-GCM encrypted vault, native Tauri v2 desktop app, optional self-hosted team server (`certeza-server`), and zero-LLM Git PR gate (`certeza-puerta`).
- **Technical and non-technical projects:** code repos, law/consulting case files, operations or study folders.

> Status: **v1.0.0** open-source release (MIT). Full Spanish/English CLI (`--lang en|es`) and desktop UI, 2,500+ automated tests, and statically audited with Cloudflare `security-audit` and Google `mantis` threat-modeling.

![certeza abstention demo](docs/imagenes/abstencion-demo.gif)

### Why certeza vs Mem0, Zep/Graphiti, and raw `CLAUDE.md` (2026)

| | **certeza** | **Mem0** | **Zep / Graphiti** | **Raw `CLAUDE.md`** |
| --- | --- | --- | --- | --- |
| **Runtime stack** | 1 Python stdlib file + SQLite FTS5 | FastAPI + Postgres/pgvector + Neo4j | Graph server / cloud service | Flat text file |
| **Mandatory dependencies** | **0** (optional ONNX/cloud extras) | Database + vector + graph stack | Graph DB + LLM extraction | 0 |
| **Abstention on missing facts** | **First-class** (verifiable receipts, 91.3% no-deception on Hard v2) | Vector top-k (always returns chunks) | Graph/vector retrieval | Depends on LLM context |
| **Agent boot overhead** | **≤ 12 KB** (~3k tokens) + 130–170 tok/hit | Per-query API / extraction calls | Per-query graph calls | Grows unbounded until degraded |
| **Human-editable files** | Plain Markdown + JSONL (Obsidian-safe) | Database records | Graph nodes/edges | Plain Markdown |
| **Privacy / Offline** | `air-gapped` enforced in code + E2EE `MEM3` | Self-host stack or cloud | Self-host graph or cloud | Local only |

![certeza desktop app](docs/imagenes/app-oscuro.png)

---

## Quickstart (2 minutes)

You need Python 3.10+ and Git. The engine looks for certeza in `~/certeza` or in `$CERTEZA_HOME`.

**One-line setup (Linux/macOS):**
```bash
git clone https://github.com/gomez5757/certeza.git ~/certeza && python3 ~/certeza/certeza.py montar .
```

**Agent / machine-to-machine (`SKILL.md` + MCP):** `montar` installs `AGENTS.md` instructions, session hooks, and ready-to-use agent skills (`skills/memoria/SKILL.md`, `skills/automejora/SKILL.md`) so Claude Code, Codex, Cursor, Windsurf or Antigravity can read and maintain project memory automatically. See [llms.txt](llms.txt) for an agent-compact index.

**Linux and macOS**

```bash
git clone https://github.com/gomez5757/certeza.git ~/certeza
python3 ~/certeza/certeza.py montar ~/path/to/your-project     # "montar" = set up
cd ~/path/to/your-project
python3 memoria/mem.py arranque                               # boot summary: state, lessons, warnings
python3 memoria/mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python3 memoria/mem.py ask "which database do we use?"
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/gomez5757/certeza.git $HOME\certeza
python $HOME\certeza\certeza.py montar C:\path\to\your-project
cd C:\path\to\your-project
python memoria\mem.py arranque
python memoria\mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python memoria\mem.py ask "which database do we use?"
```

If you clone somewhere else, set `CERTEZA_HOME` to that folder. Optional: `python -m pip install -e ".[cloud,docs]"` inside the clone adds a `certeza` command plus the cloud vault and PDF/Excel/Word indexing. A regular `pip install .` (or the wheel) also works outside the clone: it installs `plantilla/`, `skills/` and `automejora/` next to `certeza.py` and adds the `certeza` and `certeza-mcp` commands (`--version` prints the version); set `CERTEZA_HOME` to that folder (`python -c "import certeza, os; print(os.path.dirname(certeza.__file__))"`) so the project hooks can find it for cloud sync.

`montar` creates `memoria/` in your project, adds a managed section to `AGENTS.md` and installs hooks so the agent loads the memory when a session starts. From then on the agent reads and writes the memory itself; you can too, it is just files.

### MCP server (Claude Desktop, Cursor, Windsurf, Claude Code, Zed)

```bash
python ~/certeza/certeza.py mcp-config --client cursor --carpeta ~/path/to/your-project
```

It prints only the JSON snippet for that client (the destination file goes to stderr). The server is a local `stdio` process with no extra dependencies: tools `ask` and `expand` by default (221 tokens of tool definitions), `--write` adds an idempotent `decide`, and `--lectura alias=PATH` adds read-only `ask_todos` and `pulso` over other projects. It speaks MCP `2024-11-05` to `2025-11-25` (handshake) and `2026-07-28` (per-request metadata, `server/discover`). Tools take no file paths; only `memoria/` sources are indexed, in a private in-memory index, without following links and without anything that looks like a secret. Read-only use writes nothing to your project. `ask` returns what the CLI shows: the answer, `[VERIFICA]` with its alternative and up to 5 grey-zone candidates with their status marks. Measured on the hard benchmark v2 (paired A/B run 48591295931), MCP clients get the same agent ceiling as the CLI (86.2%, 0 questions differ) at 130.3 tokens per right answer.

### What is included in v1.0.0

- **Desktop & team app (`app/`):** native Tauri v2 + React + CodeMirror 6 workspace (and team web UI served by `certeza-server` at `/app`) with 6 screens — Notes, Review Inbox, Ask, Decisions, Privacy & AEPD, and Connect AIs — plus a 1-click project switcher, byte-for-byte Markdown preservation (Obsidian-compatible), strict CSP, and zero external network assets.
- **Privacy & compliance:** `air-gapped` / `privado` / `equipo` modes enforced in code, `MEM3` encrypted cloud keyring with key rotation, 24-word BIP-39 recovery kit + Shamir k-of-n, per-client crypto-erasure certificates, provenance & quarantine (`cuarentena` / `verificada`), verifiable receipts (`--recibo`), MCP access log, and AEPD technical support report.
- **Time-travel, layers & open format:** point-in-time queries (`mem.py ask --a-fecha YYYY-MM-DD`), memory layers (`project`, `private`, `team`), OAMF v0 open export/import with JSON Schema & conformance suite (`formato/`), quarantine importers (ChatGPT, Claude, Notion, Mem0, Codex), and PreToolUse safety locks (`certeza candado`).
- **Teams & CI:** `certeza-server` (`servidor/`), zero-LLM Git/PR decision gate `certeza-puerta` (`puerta/` + GitHub Action + SSH decision signing), and TypeScript SDK (`integraciones/sdk-ts/`).

```bash
python ~/certeza/certeza.py conectar --todos --carpeta ~/path/to/your-project   # preview the MCP change for 11 clients
python ~/certeza/certeza.py conectar --cliente codex --carpeta ~/path/to/your-project --aplicar  # write it, with a backup (--restaurar ID undoes it)
python ~/certeza/certeza.py doctor ~/path/to/your-project --arreglar   # safe fixes from a closed list, restorable
python ~/certeza/certeza.py demo                               # sample project, offline, a few seconds
python ~/certeza/certeza.py salud --carpeta ~/path/to/your-project     # memory health metrics
python ~/certeza/certeza.py ver --carpeta ~/path/to/your-project      # read-only HTML viewer with SVG timeline
python ~/certeza/certeza.py exportar --carpeta ~/path/to/your-project --salida backup.oamf.json
```

Once published to PyPI, the MCP server also runs without a clone: `uvx --from certeza certeza-mcp`. The `.mcpb` bundle, the MCP Registry entry and the Claude Code plugin live in `distribucion/`. Full list in [CHANGELOG.md](CHANGELOG.md).

---

## What it stores

| File | Purpose | Limit |
| --- | --- | --- |
| `memoria/estado.md` | What is in progress and what comes next. Rewritten, not appended. | 4 KB |
| `memoria/lecciones.md` | Corrections from the user, one dated line each. | 3 KB |
| `memoria/decisiones.jsonl` | Decisions and what was discarded. Append-only; `supersede` replaces the current one. | none |
| `memoria/notas/*.md` | Facts worth keeping, each with `confirmada:` (date) and `fuente:` (source). | none |
| Extra folders (`extra_dirs`) | Your own project folders (e.g. `procesos/`, `docs/`) indexed by `ask` and synced to the encrypted cloud via `.mem-config.json`. | none |
| `AGENTS.md` + state + lessons | What the agent loads at boot. | 12 KB total |

> Limits are `lint` warnings (configurable in `.mem-config.json`) to keep agent startup lightweight; `certeza` never truncates your files. The rebuildable local SQLite index and logs live in `memoria/.mem/` (git-ignored).

Search is local: SQLite FTS5 with BM25, light singular/plural and written-number matching, generic language synonyms plus per-project synonyms, and decision chains so a replaced decision never wins over the current one. An optional semantic layer (`certeza.py instalar-semantico`) adds an ONNX embedder and reranker (`snowflake-arctic-embed-m-v2.0` and `gte-multilingual-reranker-base`, both Apache-2.0), run one text at a time, without a server. Long sections are split into overlapping ~450-character chunks, each carrying its title, description and section, so nothing past the first paragraph is lost. Lexical and semantic candidates go into one pool of ~15, the reranker sees only the best chunk of each, orders them, and the same threshold decides for all of them whether to answer or abstain. Exact identifiers (ids, codes, plates, versions) skip the models. When the note may use other words than the question, `ask "<question>" --alt "<other wording>"` (repeatable) tries the rewordings only if the original abstains; a rewording's answer counts only if its document passes the same threshold with the average score of all wordings, the original included, so one lucky try cannot slip a wrong answer through.

---

## Benchmarks

`evaluar.py` runs the real `ask` flow: it takes its first answer, without looking at the expected solution, and scores it. **Answer** means the first document is the right one, its passage contains the expected value, and no superseded value leaks in. **Wrong** counts answerable questions that got a wrong answer instead of an abstention. **Abstention** means the share of unanswerable questions where `ask` correctly returned nothing. **Same-topic traps** are generated automatically: the file holding the answer is removed and the question is asked again, so the right output is "not found".

| Battery | Questions | Answer | Wrong | Abstention | Same-topic traps |
| --- | --- | --- | --- | --- | --- |
| Standard (logistics and admin, the domain the system was built on) | 38 (32 answerable + 6 unanswerable) | 87.5% | 0 | 100% | 100% (21) |
| Development exam (online shop; in the repo, not secret) | 12 (10 + 2) | 100% | 0 | 100% | 100% (8) |
| Long notes (6 notes over 1,500 characters, 30 similar minutes) | 34 (29 + 5) | 86.2% | 1 | 60% | 100% (28) |
| Anti-overfitting (6 new domains, 100 distractor notes) | 60 (48 + 12) | 79.2% | 0 | 100% | 97.1% (35) |
| Federated (`ask-todos` across 5 synthetic projects) | 10 (8 + 2 traps) | 100% | 0 | 100% | - |
| External holdout (renovation and civil works) | 36 (30 + 6) | 90.0% | 0 | 100% | 95.5% (22) |
| **Hard v2** (`--duro`: 5 large fictional projects, 309 files, 1,471 sections, 128 decisions) | 345 (269 + 76) | 71.4% | 22 | 89.5% | 66.0% (100) |

The hard benchmark (`python evaluar.py --duro`, v2 since 2026-12-09) is the realistic one and is meant to find holes, not to look good. It builds five large fictional projects in very different domains: a browser extension with a local daemon, the administration of a delivery company, a private clinic (opening hours with holiday and summer exceptions, fees changed three times, insurers with near-identical policies, a `.docx` and a 62-row `.csv`), a DevOps platform with dev, staging and prod (postmortems of 4,000-10,000 characters, runbooks in English, `[[wikilinks]]` and `dec-xxxx` citations) and a university research group (draft against approved agreement, namesakes, dense comparison tables). Its 345 questions cover 16 categories: very long notes with the answer at the end, decision chains up to v1 -> v4 with partial updates, cross-lingual questions, near-identical twin entities, negations and date ranges, typos and extreme queries, paraphrase with no shared words, numbers in words and currencies, tables and local documents, multi-hop through links, `estado.md` against stale `[REVISAR]` notes, exact codes, and four kinds of trap reported separately (same topic without the answer, a twin entity that does not exist, a false premise, another domain). It also removes the answering document for 100 questions and expects "no results". It reports Wilson 95% intervals per category, wrong answers, abstentions, leaked superseded values, grey-zone coverage, latency p50/p95/p99 and peak RAM. `--duro-rapido` runs a stratified sample of 80. `tests/test_benchmark_duro.py` audits the corpus without models: every answer is in its document, no forbidden value is still current, and no trap entity exists.

Current engine on hard v2 (GitHub Actions, Ubuntu, 2026-12-10), three headline metrics:

- **Useful precision 71.4%** (192/269, 95% interval 65.7-76.4%; dev 77.2%, sealed test 62.6%): the first passage carries the exact fact and no superseded value. An agent that also reads the grey-zone candidates reaches **83.3%** with the top 3, **83.6%** with the top 5 and **86.2%** with the top 5 plus the `[VERIFICA]` alternative (dev 94.4%, sealed test 73.8%).
- **No-deception rate 91.3%** (dev 93.8%, sealed test 87.3%): 1 - (wrong answers + answered traps) / all 345 questions. Abstaining does not deceive. 22 wrong answers and 8 answered traps.
- **Tokens per right answer 169.6** with the grey zone and `[VERIFICA]` alternatives included (64.6 for the answers alone, 140.4 for the agent ceiling).

First document right 75.8%, 22 wrong answers, 55 abstentions and 1 superseded value leaked; 8 traps answered. Best: `estado.md` 88.2%, negations 84.2%, multi-hop 82.4%, twins 81.8%, decision chains 80.6%. Worst: paraphrase 22.2%, cross-lingual 66.7%, typos 71.4%, long notes 72.4%. Traps: 100% on missing twins and off-domain, 85.7% on false premises, 73.9% on same-topic, 66.0% when the document is removed. Latency p50 574 ms, p95 1.6 s, p99 2.0 s. Peak RAM 1.48 GB. It lives in the repository, so it is a hard test, not a blind one.

**Scale stress** (`--estres-escala`): one project with 260 decisions and three giant notes of 72-82 KB, plus a hard federated test over 4 projects. 80.0% right (40/50): temporal 15/15, table listings 8/10, scattered listings 1/5, 7 wrong answers, 10 of 15 traps stopped; the current decision found among 260 in 6 of 6 cases, 0 answers mixing projects in the federated test, 60.2 tokens per query (about 98 per right answer).

**Public benchmarks** (retrieval only, no LLM, CPU, $0; details in [docs/benchmarks-publicos.md](docs/benchmarks-publicos.md)): LongMemEval_S (500 questions) R@5 96.6%, R@1 90.2%, abstention 86.7%; LoCoMo (1,986 questions) R@5 93.8%, R@1 74.7%, adversarial abstention 59.2% (up from 40.6% with the container-title filter of [docs/ola1-higiene-publicos.md](docs/ola1-higiene-publicos.md)); MIRACL dev (648 Spanish and 799 English queries, about 2,000 random distractors per language) nDCG@10 0.845 and 0.836. These figures measure retrieval, not an answer written by a model, so they are not comparable with leaderboards that use an LLM reader and judge.

**Turbo CI v3**: the whole suite runs as 39 parallel jobs on GitHub Actions in about **80 seconds** warm (decoupled vector cache across hard v2 and scale stress), supports **same-runner paired A/B** (`base_ref` / `ab_responde_a`, 0 Intel/AMD INT8 CPU noise with exact McNemar), and an offline replay of the trace re-scores every question in 0.1 s without loading models. See [docs/fase-b-tanda3.md](docs/fase-b-tanda3.md).

**Combined release 2026-12-10** (one same-runner paired A/B against `b547772`, 345/345 pairs on the same CPU): top-5 grey zone with a 2-line micro-window and one `[VERIFICA]` alternative ([docs/palanca1-microventana-top5.md](docs/palanca1-microventana-top5.md)), dated history, table listings and two-step multi-hop ([docs/palancas-2-4-5.md](docs/palancas-2-4-5.md)), entity-only grey zone and a vector LRU ([docs/ola2-techo-entrega.md](docs/ola2-techo-entrega.md)), bug fixes and hardening ([docs/ola1-higiene-publicos.md](docs/ola1-higiene-publicos.md)) and a shared semantic worker ([docs/worker-global.md](docs/worker-global.md)). Engine alone +3 / -0 (exact McNemar p = 0.25), agent ceiling +16 / -0 (p = 3e-5; dev +10, sealed test +6), scale stress +11 / -0 (p = 0.001), removal traps, blind calibration and classic batteries unchanged. The reranker stays INT8: FP16, FP32 and UINT8 were measured and did not pay off ([docs/palanca3-reranker-fp16.md](docs/palanca3-reranker-fp16.md)).

**Fixed mid-band gate** (on by default, 0 ms): with the default reranker, a candidate accepted only by mid score and gap also needs `logit + 0.50 * gap >= 0.20`. The threshold was chosen on dev + blind calibration only. In a same-runner paired A/B it blocked 2 wrong answers on hard v2 and stopped 1 more blind-calibration trap, with 0 right answers lost in any battery and no change on the sealed test, removal traps or scale stress (McNemar p = 0.5). Details in [docs/gate-fijo.md](docs/gate-fijo.md).

**Optional conformal calibration** (`mem.py index --calibracion-conformal` or `MEM_CONFORMAL=1`, off by default): runs local synthetic Split Conformal calibration per project (`calibracion_conformal.py`) and adds a combined `logit + 0.50 * gap` gate with 0 ms query overhead and replaces the fixed gate with a per-project threshold (improves removal traps +5.0 pp and blind-calibration trap abstention +10.0 pp with 0 regressions on hard v2; details in [docs/calibracion-conformal.md](docs/calibracion-conformal.md)).

Five general rules got it there, none tied to a project. Exact codes and versions: a code or version the memory never mentions (`RC-77199`, `2.4.0`) means "not found" at once, and pasted or re-separated forms match (`7788KZT` = `7788 KZT`, `v2.6` = `2.6.0`). Tables: each row is scored with its header and the answer is "header + row"; a row whose asked column is empty (`-`) does not answer. A number counts next to its word (`step 4` is not `day 4`), and a section title carrying a version or date goes in front of the passage. Current state: with "now", "current" or "in progress", the matching `estado.md` line wins over older notes, and a note past its review date drops behind a current decision. Explicit qualifiers: a weekday, a month (also `oct`, `dic`), a code or a capitalised name in the question must appear in the passage, or the engine abstains.

The thresholds favour precision: across these batteries and their traps the engine gives 4 wrong answers where the previous version gave 22, at the cost of abstaining on some heavily paraphrased questions. They were calibrated only on the standard, development and long-notes batteries; the anti-overfitting battery, the external holdout and real projects were used only to check.

With `--alt` and two rewordings per question written blind (by a model that saw only the question text, never the notes or expected answers), long notes rise to 86.2% and anti-overfitting to 85.4%; the other batteries and three real projects do not change, there are no new wrong answers and every trap still abstains. A question that the original wording answers costs nothing extra; one that abstains costs about 0.45 s more per rewording.

Reproduce with `python evaluar.py --benchmark --anti-overfit --federado` and `python evaluar.py --duro` (run one at a time). Add `--alts docs/alts-ciegas.json` (the blind rewordings of the public batteries, `{question: [rewordings]}`) to measure `--alt`. The external holdout is a private JSON kept outside the repository so nobody tunes against it; point `CERTEZA_EXAMEN_EXTERNO` at your own file to run one. Its format is in `python evaluar.py --help`.

**Read these numbers with care.** They come from synthetic, tidy memories. Real memories are messier: notes use different words from the question, names repeat across clients, and facts go stale. On real projects the hit rate is lower, and most misses are paraphrased questions that share no words with the note. The design choice is to **abstain rather than invent**: a wrong answer stated with confidence costs more than "not found, look here instead".

---

## Design

**Modular source, single-file distribution and `.pyc` cache.** The engine is maintained as 14 cohesive modules under `motor/` and deterministically amalgamated by `python ensamblar_mem.py` into `plantilla/mem.py` (single version in `pyproject.toml`). Each project receives a thin launcher (`memoria/mem.py`) plus the engine module (`memoria/_mem_motor.py`), so Python reuses the compiled `.pyc` cache on every CLI call while staying 100% portable with zero installs (including cloud sandboxes and CI). `python certeza.py propagar` updates every registered project. The engine is never synced through the cloud: only data travels, code always comes from this template.

**How the encrypted cloud works (`certeza.py nube ...`).** Only data files (`.md`, `.jsonl`, `.json`, `.txt`, `.csv`) from `memoria/` and the folders you list are packed. The package is encrypted on your machine with AES-256-GCM, using a random 32-byte key stored in `~/.certeza/nube.json` (or a long passphrase stretched with scrypt). The header (project, revision, parents, manifest digest) is authenticated, so a package from another project or a tampered one is rejected before anything local changes. Each upload is an immutable revision that names its parents; two machines uploading at once create visible branches that the next sync merges, and differing files are kept aside in `memoria/.mem/conflictos/` until you resolve them. Backends are GitHub Releases on a **private** repository, an S3-compatible bucket such as Cloudflare R2, Google Drive through its REST API (hidden app folder by default, OAuth2 with PKCE, no extra dependency) or any synced local folder (Google Drive for desktop, OneDrive, Dropbox, a NAS or a USB drive). You can also add one or more **mirrors**: the package is encrypted once and the same blob goes to every destination; a mirror that is offline only raises a warning, reads fall back to a mirror when the main destination is down, and `nube espejo sincronizar --todos` copies whatever a mirror missed. Setup guide: [docs/nube-backends.md](docs/nube-backends.md). certeza checks every destination is private before uploading and holds the upload if it sees something that looks like a secret. Lose the key and the cloud copy is unreadable, by design.

**Optional multi-user server (`certeza-server`, separate package in `servidor/`).** One self-hosted container for 100 to 500 users: one SQLite per workspace, the same engine and answers as local (345/345 identical on hard v2, lexical contract test), REST API and stateless MCP over HTTP (2026-07-28 and 2025-11-25), API keys hashed with scrypt and optional external OAuth JWT. It is not end-to-end encrypted: privacy comes from hosting it yourself. The base package keeps zero dependencies. Guide: [docs/certeza-server.md](docs/certeza-server.md).

**Why it works for non-technical projects.** Nothing requires code, tests or GitHub. A folder of client emails or study notes gets the same state file, lessons, decisions and search. The agent does the bookkeeping: it rewrites the state at the end of a task, logs decisions with their reasons, and asks memory before re-deciding something.

**Other guarantees.**

- What leaves your machine: nothing, except `instalar-semantico` (downloads pinned models), `nube` (encrypted packages to your vault), `automejora.py mejorar` (sends your instructions to the model you choose, announced up front) and the optional `memoria/sincronizar.sh` hook (plain-text push only to a GitHub repository that `gh` confirms is private, and only after `mem.py lint --fast` passes).
- Concurrency: OS file locks, atomic writes and an idempotent inbox for parallel chats.
- Repeated mistakes get a lock, not more text: a test, a hook or a rule in `.automejora/candados.json`.

---

## Repository layout

```text
certeza/
├── certeza.py          # Master CLI: montar, propagar, doctor, pulso, ask-todos, nube, instalar-semantico
├── registro.py        # Per-machine project registry in ~/.certeza/proyectos.json
├── federacion.py      # Cross-project pulse and search
├── mcp_server.py      # MCP stdio transport (JSON-RPC, protocol profiles, cancellation, stdout shield)
├── mcp_tools.py       # MCP tool contract and the private child process that runs the engine
├── mcp_workspace.py   # Safe read-only access to memoria/ and idempotent decisions for MCP
├── mcp_config.py      # `certeza mcp-config`: client configuration snippets
├── motor/                 # Cohesive engine modules (source of truth)
├── ensamblar_mem.py       # Deterministic amalgamator: motor/ -> plantilla/mem.py
├── comandos/              # CLI subcommands (montar, doctor, conectar, salud, examen, exportar, candado, firma...)
├── nube/                  # Encrypted cloud copy (MEM3 keyring, crypto, packaging, backends, sync)
├── app/                   # certeza-app: Tauri v2 desktop app + React/CodeMirror UI + Python stdio RPC sidecar
├── servidor/              # certeza-server: optional self-hosted multi-user REST + HTTP MCP server + /app web UI
├── puerta/                # certeza-puerta: zero-LLM Git/PR decision gate (pre-commit + GitHub Action)
├── formato/               # OAMF v0 open export/import schema, validator and conformance suite
├── importadores/          # Quarantine importers (ChatGPT, Claude, Notion, Mem0, Codex)
├── ingesta/               # Verified document ingestion and consolidation
├── integraciones/         # TypeScript SDK for certeza-server
├── distribucion/          # Claude Code plugin, .mcpb bundle and MCP Registry manifest
├── visor/                 # Read-only HTML viewer and SVG decision timeline
├── calibracion_conformal.py # Optional synthetic Split Conformal calibration (--calibracion-conformal)
├── evaluar.py             # Benchmarks of the real ask flow
├── turbo_bench.py         # Turbo CI v3 runner (39 shards, paired A/B, offline replay)
├── comprobar.py           # Fast health check without AI
├── plantilla/             # Generated mem.py, thin .pyc launcher, hooks, AGENTS.md section, sync script
├── automejora/            # Self-improvement loop with locks and a held-out exam
├── skills/                # Agent skills (memoria, metaharness, automejora, ingerir)
└── tests/                 # python -m pytest -q tests
```

Personal preferences (language, local paths, tools) go in `~/.certeza/reglas-personales.md`, outside Git; `certeza.py propagar-reglas` appends them after the generic rules in your agents' global instruction files.

---

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Licensed under the [MIT License](LICENSE).

> **Teams, regulated firms & air-gapped deployments:** Individual local use is 100% free under MIT with no limits. If you are deploying `certeza` across a team (`certeza-server`, RBAC, quarantine approval, AEPD compliance or air-gapped workstations), open a GitHub issue tagged `team` so we can prioritize what you need.
