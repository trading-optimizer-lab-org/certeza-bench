# certeza

[English](../../README.md) · [Español](README.es.md) · **中文** · [हिन्दी](README.hi.md) · [Português](README.pt.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Русский](README.ru.md) · [العربية](README.ar.md)

面向 AI 智能体（Claude Code、Codex、Antigravity 以及任何能运行 Python 的智能体）的本地优先项目记忆。
它把项目掌握的信息以纯文本文件的形式保存在项目内部，用包含答案的那句原话来回答问题；当记忆中没有答案时，它会**选择不作答，而不是瞎猜**。

- **可直接阅读、可做 diff 的纯文本文件：** 状态、经验和笔记用 Markdown，决策用 JSONL，外加一个随时可重建的本地 SQLite 索引。
- **0 个必需依赖：** 引擎只是一个 Python 文件，仅依赖标准库即可运行。
- **0 个常驻服务：** 每项功能都是一条简短命令或一个智能体钩子（hook）。
- **以“拒答”为先的检索：** 如果没有任何段落能把你提问中的词关联起来，`ask` 会直接说明。
- **可选的端到端加密云端副本：** AES-256-GCM，在你的电脑上加密，存放在你自己拥有的存储库中。
- **技术与非技术项目皆可：** 代码仓库之外，邮件、销售、运营或学习资料文件夹也同样适用，只要由 AI 智能体来操作。

> **v1.0.0** (MIT). See [English README](../../README.md) or [Español](README.es.md) for the latest v1.0.0 features (desktop app, team server, OAMF, privacy & AEPD).

---

## 快速上手（2 分钟）

你需要 Python 3.10+ 和 Git。引擎会在 `~/certeza` 或 `$CERTEZA_HOME` 中查找 certeza。

**Linux 和 macOS**

```bash
git clone https://github.com/gomez5757/certeza.git ~/certeza
python3 ~/certeza/certeza.py montar ~/path/to/your-project     # "montar" = set up
cd ~/path/to/your-project
python3 memoria/mem.py arranque                               # boot summary: state, lessons, warnings
python3 memoria/mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python3 memoria/mem.py ask "which database do we use?"
```

**Windows（PowerShell）**

```powershell
git clone https://github.com/gomez5757/certeza.git $HOME\certeza
python $HOME\certeza\certeza.py montar C:\path\to\your-project
cd C:\path\to\your-project
python memoria\mem.py arranque
python memoria\mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python memoria\mem.py ask "which database do we use?"
```

如果克隆到其他位置，请把 `CERTEZA_HOME` 设为该文件夹。可选：在克隆目录中执行 `python -m pip install -e ".[cloud,docs]"`，即可获得 `certeza` 命令，以及云端存储库和 PDF/Excel/Word 索引功能。

`montar`（意为“安装、搭建”）会在你的项目中创建 `memoria/`，在 `AGENTS.md` 中添加一个受管理的段落，并安装钩子，让智能体在会话开始时加载记忆。此后智能体会自行读写记忆；你也可以手动读写，因为它们只是普通文件。

---

## 存储内容

| 文件 | 用途 | 上限 |
| --- | --- | --- |
| `memoria/estado.md` | 正在进行的工作和下一步计划。整体重写，而非追加。 | 4 KB |
| `memoria/lecciones.md` | 用户给出的纠正，每条一行并注明日期。 | 3 KB |
| `memoria/decisiones.jsonl` | 已做的决策以及被放弃的方案。只追加；`supersede` 用于替换当前有效的决策。 | 无 |
| `memoria/notas/*.md` | 值得保留的事实，每条都带 `confirmada:`（日期）和 `fuente:`（来源）。 | 无 |
| `AGENTS.md` + 状态 + 经验 | 智能体启动时加载的内容。 | 合计 12 KB |

检索完全在本地进行：SQLite FTS5 配合 BM25，使用通用语言同义词加上各项目自己的同义词，并通过决策链确保被替换的决策永远不会压过当前有效的决策。可选的语义层（`certeza.py instalar-semantico`）会添加一个 ONNX 向量模型和重排序模型（`snowflake-arctic-embed-m-v2.0` 和 `gte-multilingual-reranker-base`，均为 Apache-2.0 许可），逐条处理文本，无需服务器。

---

## 基准测试

`evaluar.py` 运行真实的 `ask` 流程：取它给出的第一个答案，不参考预期答案，直接评分。**作答**表示第一个文档正确、其段落包含预期值，并且没有混入已被替换的旧值。**拒答**表示在无法回答的问题中，`ask` 正确地什么都没返回的比例。

| 测试集 | 问题数 | 作答 | 拒答 |
| --- | --- | --- | --- |
| 标准集（物流与行政管理，即系统最初构建所针对的领域） | 38（32 道可答 + 6 道不可答） | 87.5% | 100% |
| 开发考试（网店；在仓库中，并非保密） | 12（10 + 2） | 100% | 100% |
| 防过拟合（6 个新领域，100 条干扰笔记） | 60（48 + 12） | 83.3% | 100% |
| 联邦检索（`ask-todos` 跨 5 个合成项目） | 10（8 + 2 道陷阱题） | 100% | 100% |
| 外部保留集（装修与土木工程） | 36（30 + 6） | 90.0% | 100% |
| **困难集**（`--duro`：2 个大型虚构项目，433 个小节，48 条决定） | 103（77 + 26） | 74.0% | 92.3% |

复现命令：`python evaluar.py --benchmark --anti-overfit --federado`（一次只运行一个）。外部保留集是一个私有 JSON，存放在仓库之外，以免有人针对它调参；把 `CERTEZA_EXAMEN_EXTERNO` 指向你自己的文件即可运行。其格式见 `python evaluar.py --help`。

**请谨慎看待这些数字。** 它们来自人工合成、整理得很干净的记忆。真实的记忆要杂乱得多：笔记的用词和提问不同，不同客户之间名字会重复，事实也会过时。在真实项目中命中率会更低，大多数未命中的情况是换了说法、与笔记没有任何共同词语的问题。设计上的取舍是**宁可拒答，也不编造**：一个自信满满的错误答案，代价远高于一句“没找到，请看这里”。

---

## 设计

**为什么 `mem.py` 是单个可移植文件。** 每个项目都在 `memoria/mem.py` 中携带一份引擎副本，因此在任何装有 Python 的机器上都能直接运行，无需安装，包括云端沙箱和 CI。主副本保存在本仓库中，`python certeza.py propagar` 会更新所有已登记的项目。引擎从不通过云端同步：只有数据会传输，代码始终来自本模板。

**加密云端如何工作（`certeza.py nube ...`）。** 只会打包 `memoria/` 以及你指定文件夹中的数据文件（`.md`、`.jsonl`、`.json`、`.txt`、`.csv`）。数据包在你的电脑上用 AES-256-GCM 加密，密钥是随机生成的 32 字节密钥，保存在 `~/.certeza/nube.json` 中（也可以使用经 scrypt 强化的长口令）。包头（项目、修订版本、父版本、清单摘要）经过认证，因此来自其他项目或被篡改的数据包会在本地发生任何改动之前被拒绝。每次上传都是一个不可变的修订版本，并注明其父版本；两台机器同时上传会产生可见的分支，由下一次同步合并，存在差异的文件会被暂存到 `memoria/.mem/conflictos/`，直到你处理完毕。存储后端可以是**私有**仓库上的 GitHub Releases，也可以是 Cloudflare R2 等兼容 S3 的存储桶；certeza 在上传前会检查存储库是否为私有，如果发现疑似密钥或口令之类的机密内容，会暂停上传。一旦丢失密钥，云端副本将无法读取，这是有意为之的设计。

**为什么同样适用于非技术项目。** 它不要求代码、测试或 GitHub。一个存放客户邮件或学习笔记的文件夹，同样拥有状态文件、经验、决策和检索。记录工作由智能体完成：任务结束时重写状态，记录决策及其理由，并在重新做决定之前先查询记忆。

**其他保障。**

- 哪些内容会离开你的电脑：除以下几项外，什么都不会。`instalar-semantico`（下载固定版本的模型）、`nube`（把加密包上传到你的存储库）、`automejora.py mejorar`（把你的指令发送给你选择的模型，并会事先告知），以及可选的 `memoria/sincronizar.sh` 钩子（仅向经 `gh` 确认为私有的 GitHub 仓库推送纯文本，且只在 `mem.py lint --fast` 通过之后）。
- 并发：操作系统级文件锁、原子写入，以及供并行对话使用的幂等收件箱。
- 重复出现的错误会被加上一道“锁”，而不是再写一段说明：一个测试、一个钩子，或 `.automejora/candados.json` 中的一条规则。

---

## 仓库结构

```text
certeza/
├── certeza.py          # Master CLI: montar, propagar, doctor, pulso, ask-todos, nube, instalar-semantico
├── registro.py        # Per-machine project registry in ~/.certeza/proyectos.json
├── federacion.py      # Cross-project pulse and search
├── evaluar.py         # Benchmarks of the real ask flow
├── comprobar.py       # Fast health check without AI
├── nube/              # Encrypted cloud copy (crypto, packaging, backends, sync)
├── plantilla/         # What gets copied into each project: mem.py, hooks, AGENTS.md section, sync script
├── automejora/        # Self-improvement loop with locks and a held-out exam
├── skills/            # Agent skills (memoria, metaharness, automejora)
└── tests/             # python -m pytest -q tests
```

个人偏好（语言、本地路径、工具）放在 `~/.certeza/reglas-personales.md` 中，不纳入 Git；`certeza.py propagar-reglas` 会把它们追加到各智能体全局指令文件中的通用规则之后。

---

## 贡献与安全

请参阅 [CONTRIBUTING.md](../../CONTRIBUTING.md) 和 [SECURITY.md](../../SECURITY.md)。本项目采用 [MIT 许可证](../../LICENSE)。
