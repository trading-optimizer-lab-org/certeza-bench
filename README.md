# memori

**English** · [Español](docs/i18n/README.es.md) · [中文](docs/i18n/README.zh.md) · [हिन्दी](docs/i18n/README.hi.md) · [Português](docs/i18n/README.pt.md) · [Français](docs/i18n/README.fr.md) · [Deutsch](docs/i18n/README.de.md) · [日本語](docs/i18n/README.ja.md) · [한국어](docs/i18n/README.ko.md) · [Русский](docs/i18n/README.ru.md) · [العربية](docs/i18n/README.ar.md)

Local-first project memory for AI agents (Claude Code, Codex, Antigravity and any agent that can run Python).
It keeps what a project knows in plain files inside the project, answers questions with the exact sentence that holds the answer, and **abstains instead of guessing** when the memory does not contain it.

- **Plain files you can read and diff:** Markdown for state, lessons and notes, JSONL for decisions, a local SQLite index that can be rebuilt at any time.
- **0 mandatory dependencies:** the engine is one Python file that runs on the standard library.
- **0 resident servers:** every feature is a short command or an agent hook.
- **Abstention-first retrieval:** if no passage links the words you asked about, `ask` says so.
- **Optional end-to-end encrypted cloud copy:** AES-256-GCM, encrypted on your machine, stored in a vault you own.
- **Technical and non-technical projects:** code repositories, but also email, sales, operations or study folders, as long as an AI agent operates it.

> Status: early open-source release. The codebase, CLI messages and templates are mostly in Spanish; English docs come first.

---

## Quickstart (2 minutes)

You need Python 3.10+ and Git. The engine looks for memori in `~/memori` or in `$MEMORI_HOME`.
Replace `REPO_URL` below with the clone URL of this repository (the green "Code" button on its GitHub page).

**Linux and macOS**

```bash
git clone REPO_URL ~/memori
python3 ~/memori/memori.py montar ~/path/to/your-project     # "montar" = set up
cd ~/path/to/your-project
python3 memoria/mem.py arranque                               # boot summary: state, lessons, warnings
python3 memoria/mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python3 memoria/mem.py ask "which database do we use?"
```

**Windows (PowerShell)**

```powershell
git clone REPO_URL $HOME\memori
python $HOME\memori\memori.py montar C:\path\to\your-project
cd C:\path\to\your-project
python memoria\mem.py arranque
python memoria\mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python memoria\mem.py ask "which database do we use?"
```

If you clone somewhere else, set `MEMORI_HOME` to that folder. Optional: `python -m pip install -e ".[cloud,docs]"` inside the clone adds a `memori` command plus the cloud vault and PDF/Excel/Word indexing. A regular `pip install .` (or the wheel) also works outside the clone: it installs `plantilla/`, `skills/` and `automejora/` next to `memori.py`; set `MEMORI_HOME` to that folder (`python -c "import memori, os; print(os.path.dirname(memori.__file__))"`) so the project hooks can find it for cloud sync.

`montar` creates `memoria/` in your project, adds a managed section to `AGENTS.md` and installs hooks so the agent loads the memory when a session starts. From then on the agent reads and writes the memory itself; you can too, it is just files.

### MCP server (Claude Desktop, Cursor, Windsurf, Claude Code, Zed)

```bash
python ~/memori/memori.py mcp-config --client cursor --carpeta ~/path/to/your-project
```

It prints only the JSON snippet for that client (the destination file goes to stderr). The server is a local `stdio` process with no extra dependencies: tools `ask` and `expand` by default (221 tokens of tool definitions), `--write` adds an idempotent `decide`, and `--lectura alias=PATH` adds read-only `ask_todos` and `pulso` over other projects. It speaks MCP `2024-11-05` to `2025-11-25` (handshake) and `2026-07-28` (per-request metadata, `server/discover`). Tools take no file paths; only `memoria/` sources are indexed, in a private in-memory index, without following links and without anything that looks like a secret. Read-only use writes nothing to your project.

---

## What it stores

| File | Purpose | Limit |
| --- | --- | --- |
| `memoria/estado.md` | What is in progress and what comes next. Rewritten, not appended. | 4 KB |
| `memoria/lecciones.md` | Corrections from the user, one dated line each. | 3 KB |
| `memoria/decisiones.jsonl` | Decisions and what was discarded. Append-only; `supersede` replaces the current one. | none |
| `memoria/notas/*.md` | Facts worth keeping, each with `confirmada:` (date) and `fuente:` (source). | none |
| `AGENTS.md` + state + lessons | What the agent loads at boot. | 12 KB total |

Search is local: SQLite FTS5 with BM25, light singular/plural and written-number matching, generic language synonyms plus per-project synonyms, and decision chains so a replaced decision never wins over the current one. An optional semantic layer (`memori.py instalar-semantico`) adds an ONNX embedder and reranker (`snowflake-arctic-embed-m-v2.0` and `gte-multilingual-reranker-base`, both Apache-2.0), run one text at a time, without a server. Long sections are split into overlapping ~450-character chunks, each carrying its title, description and section, so nothing past the first paragraph is lost. Lexical and semantic candidates go into one pool of ~15, the reranker sees only the best chunk of each, orders them, and the same threshold decides for all of them whether to answer or abstain. Exact identifiers (ids, codes, plates, versions) skip the models. When the note may use other words than the question, `ask "<question>" --alt "<other wording>"` (repeatable) tries the rewordings only if the original abstains; a rewording's answer counts only if its document passes the same threshold with the average score of all wordings, the original included, so one lucky try cannot slip a wrong answer through.

---

## Benchmarks

`evaluar.py` runs the real `ask` flow: it takes its first answer, without looking at the expected solution, and scores it. **Answer** means the first document is the right one, its passage contains the expected value, and no superseded value leaks in. **Wrong** counts answerable questions that got a wrong answer instead of an abstention. **Abstention** means the share of unanswerable questions where `ask` correctly returned nothing. **Same-topic traps** are generated automatically: the file holding the answer is removed and the question is asked again, so the right output is "not found".

| Battery | Questions | Answer | Wrong | Abstention | Same-topic traps |
| --- | --- | --- | --- | --- | --- |
| Standard (logistics and admin, the domain the system was built on) | 38 (32 answerable + 6 unanswerable) | 87.5% | 0 | 100% | 100% (21) |
| Development exam (online shop; in the repo, not secret) | 12 (10 + 2) | 100% | 0 | 100% | 100% (8) |
| Long notes (6 notes over 1,500 characters, 30 similar minutes) | 34 (29 + 5) | 82.8% | 2 | 80% | 100% (28) |
| Anti-overfitting (6 new domains, 100 distractor notes) | 60 (48 + 12) | 83.3% | 0 | 100% | 100% (35) |
| Federated (`ask-todos` across 5 synthetic projects) | 10 (8 + 2 traps) | 100% | 0 | 100% | - |
| External holdout (renovation and civil works) | 36 (30 + 6) | 90.0% | 0 | 100% | 95.5% (22) |
| **Hard v2** (`--duro`: 5 large fictional projects, 309 files, 1,471 sections, 128 decisions) | 345 (269 + 76) | 68.0% | 32 | 90.8% | 65.0% (100) |

The hard benchmark (`python evaluar.py --duro`, v2 since 2026-12-09) is the realistic one and is meant to find holes, not to look good. It builds five large fictional projects in very different domains: a browser extension with a local daemon, the administration of a delivery company, a private clinic (opening hours with holiday and summer exceptions, fees changed three times, insurers with near-identical policies, a `.docx` and a 62-row `.csv`), a DevOps platform with dev, staging and prod (postmortems of 4,000-10,000 characters, runbooks in English, `[[wikilinks]]` and `dec-xxxx` citations) and a university research group (draft against approved agreement, namesakes, dense comparison tables). Its 345 questions cover 16 categories: very long notes with the answer at the end, decision chains up to v1 -> v4 with partial updates, cross-lingual questions, near-identical twin entities, negations and date ranges, typos and extreme queries, paraphrase with no shared words, numbers in words and currencies, tables and local documents, multi-hop through links, `estado.md` against stale `[REVISAR]` notes, exact codes, and four kinds of trap reported separately (same topic without the answer, a twin entity that does not exist, a false premise, another domain). It also removes the answering document for 100 questions and expects "no results". It reports Wilson 95% intervals per category, wrong answers, abstentions, leaked superseded values, grey-zone coverage, latency p50/p95/p99 and peak RAM. `--duro-rapido` runs a stratified sample of 80. `tests/test_benchmark_duro.py` audits the corpus without models: every answer is in its document, no forbidden value is still current, and no trap entity exists.

Current engine on hard v2 (GitHub Actions, Ubuntu, 2026-12-10), three headline metrics:

- **Useful precision 68.0%** (183/269, 95% interval 62.2-73.3%): the first passage carries the exact fact and no superseded value. An agent that also reads the top-3 grey-zone candidates would reach **77.3%**.
- **No-deception rate 88.7%**: 1 - (wrong answers + answered traps) / all 345 questions. Abstaining does not deceive.
- **Tokens per right answer 106.0** with the grey zone included (67.0 for the answers alone).

First document right 75.1%, 32 wrong answers, 54 abstentions and 1 superseded value leaked; 7 traps answered, down from 12. Best: negations 84.2%, `estado.md` 82.4%, twins 81.8%, decision chains 77.4%. Worst: paraphrase 22.2%, typos 61.9%, long notes 65.5%, cross-lingual 66.7%; multi-hop rose to 70.6%. Traps: 100% on missing twins and off-domain, 85.7% on false premises, 78.3% on same-topic, 65.0% when the document is removed. Latency p50 622 ms, p95 1.4 s, p99 1.9 s. Peak RAM 1.68 GB. It lives in the repository, so it is a hard test, not a blind one.

**Scale stress** (`--estres-escala`): one project with 260 decisions and three giant notes of 72-82 KB, plus a hard federated test over 4 projects. 56.0% right (28/50), the current decision found among 260 in 6 of 6 cases, 0 answers mixing projects in the federated test, 51.8 tokens per query.

**Public benchmarks** (retrieval only, no LLM, CPU, $0; details in [docs/benchmarks-publicos.md](docs/benchmarks-publicos.md)): LongMemEval_S (500 questions) R@5 96.6%, R@1 90.2%, abstention 86.7%; LoCoMo (1,986 questions) R@5 93.8%, R@1 74.7%; MIRACL dev (648 Spanish and 799 English queries, about 2,000 random distractors per language) nDCG@10 0.845 and 0.836. These figures measure retrieval, not an answer written by a model, so they are not comparable with leaderboards that use an LLM reader and judge.

**Turbo CI**: the whole suite runs as 30 parallel jobs on GitHub Actions in about 3 minutes, and an offline replay of the trace re-scores every question in 0.1 s without loading models.

Five general rules got it there, none tied to a project. Exact codes and versions: a code or version the memory never mentions (`RC-77199`, `2.4.0`) means "not found" at once, and pasted or re-separated forms match (`7788KZT` = `7788 KZT`, `v2.6` = `2.6.0`). Tables: each row is scored with its header and the answer is "header + row"; a row whose asked column is empty (`-`) does not answer. A number counts next to its word (`step 4` is not `day 4`), and a section title carrying a version or date goes in front of the passage. Current state: with "now", "current" or "in progress", the matching `estado.md` line wins over older notes, and a note past its review date drops behind a current decision. Explicit qualifiers: a weekday, a month (also `oct`, `dic`), a code or a capitalised name in the question must appear in the passage, or the engine abstains.

The thresholds favour precision: across these batteries and their traps the engine gives 4 wrong answers where the previous version gave 22, at the cost of abstaining on some heavily paraphrased questions. They were calibrated only on the standard, development and long-notes batteries; the anti-overfitting battery, the external holdout and real projects were used only to check.

With `--alt` and two rewordings per question written blind (by a model that saw only the question text, never the notes or expected answers), long notes rise to 86.2% and anti-overfitting to 85.4%; the other batteries and three real projects do not change, there are no new wrong answers and every trap still abstains. A question that the original wording answers costs nothing extra; one that abstains costs about 0.45 s more per rewording.

Reproduce with `python evaluar.py --benchmark --anti-overfit --federado` and `python evaluar.py --duro` (run one at a time). Add `--alts docs/alts-ciegas.json` (the blind rewordings of the public batteries, `{question: [rewordings]}`) to measure `--alt`. The external holdout is a private JSON kept outside the repository so nobody tunes against it; point `MEMORI_EXAMEN_EXTERNO` at your own file to run one. Its format is in `python evaluar.py --help`.

**Read these numbers with care.** They come from synthetic, tidy memories. Real memories are messier: notes use different words from the question, names repeat across clients, and facts go stale. On real projects the hit rate is lower, and most misses are paraphrased questions that share no words with the note. The design choice is to **abstain rather than invent**: a wrong answer stated with confidence costs more than "not found, look here instead".

---

## Design

**Why `mem.py` is one portable file.** Each project carries its own copy of the engine in `memoria/mem.py`, so it works on any machine with Python and no install step, including cloud sandboxes and CI. The master copy lives in this repository and `python memori.py propagar` updates every registered project. The engine is never synced through the cloud: only data travels, code always comes from this template.

**How the encrypted cloud works (`memori.py nube ...`).** Only data files (`.md`, `.jsonl`, `.json`, `.txt`, `.csv`) from `memoria/` and the folders you list are packed. The package is encrypted on your machine with AES-256-GCM, using a random 32-byte key stored in `~/.memori/nube.json` (or a long passphrase stretched with scrypt). The header (project, revision, parents, manifest digest) is authenticated, so a package from another project or a tampered one is rejected before anything local changes. Each upload is an immutable revision that names its parents; two machines uploading at once create visible branches that the next sync merges, and differing files are kept aside in `memoria/.mem/conflictos/` until you resolve them. Backends are GitHub Releases on a **private** repository or an S3-compatible bucket such as Cloudflare R2; memori checks the vault is private before uploading and holds the upload if it sees something that looks like a secret. Lose the key and the cloud copy is unreadable, by design.

**Why it works for non-technical projects.** Nothing requires code, tests or GitHub. A folder of client emails or study notes gets the same state file, lessons, decisions and search. The agent does the bookkeeping: it rewrites the state at the end of a task, logs decisions with their reasons, and asks memory before re-deciding something.

**Other guarantees.**

- What leaves your machine: nothing, except `instalar-semantico` (downloads pinned models), `nube` (encrypted packages to your vault), `automejora.py mejorar` (sends your instructions to the model you choose, announced up front) and the optional `memoria/sincronizar.sh` hook (plain-text push only to a GitHub repository that `gh` confirms is private, and only after `mem.py lint --fast` passes).
- Concurrency: OS file locks, atomic writes and an idempotent inbox for parallel chats.
- Repeated mistakes get a lock, not more text: a test, a hook or a rule in `.automejora/candados.json`.

---

## Repository layout

```text
memori/
├── memori.py          # Master CLI: montar, propagar, doctor, pulso, ask-todos, nube, instalar-semantico
├── registro.py        # Per-machine project registry in ~/.memori/proyectos.json
├── federacion.py      # Cross-project pulse and search
├── mcp_server.py      # MCP stdio transport (JSON-RPC, protocol profiles, cancellation, stdout shield)
├── mcp_tools.py       # MCP tool contract and the private child process that runs the engine
├── mcp_workspace.py   # Safe read-only access to memoria/ and idempotent decisions for MCP
├── mcp_config.py      # `memori mcp-config`: client configuration snippets
├── evaluar.py         # Benchmarks of the real ask flow
├── comprobar.py       # Fast health check without AI
├── nube/              # Encrypted cloud copy (crypto, packaging, backends, sync)
├── plantilla/         # What gets copied into each project: mem.py, hooks, AGENTS.md section, sync script
├── automejora/        # Self-improvement loop with locks and a held-out exam
├── skills/            # Agent skills (memoria, metaharness, automejora)
└── tests/             # python -m pytest -q tests
```

Personal preferences (language, local paths, tools) go in `~/.memori/reglas-personales.md`, outside Git; `memori.py propagar-reglas` appends them after the generic rules in your agents' global instruction files.

---

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Licensed under the [MIT License](LICENSE).
