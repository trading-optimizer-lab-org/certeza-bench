# certeza

[English](../../README.md) · [Español](README.es.md) · [中文](README.zh.md) · [हिन्दी](README.hi.md) · [Português](README.pt.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · **日本語** · [한국어](README.ko.md) · [Русский](README.ru.md) · [العربية](README.ar.md)

AI エージェント (Claude Code、Codex、Antigravity、そして Python を実行できるあらゆるエージェント) のための、ローカルファーストなプロジェクトメモリです。
プロジェクトが知っていることをプロジェクト内のプレーンなファイルに保存し、質問には答えが書かれている文そのものを返します。メモリに答えがないときは、**推測せずに回答を控えます**。

- **読めて diff も取れるプレーンなファイル:** 状態・教訓・メモは Markdown、決定事項は JSONL、そしていつでも再構築できるローカルの SQLite インデックス。
- **必須の依存関係は 0:** エンジンは標準ライブラリだけで動く 1 つの Python ファイルです。
- **常駐サーバーは 0:** すべての機能は短いコマンドか、エージェントのフックです。
- **回答の控えを優先する検索:** 質問した語どうしを結びつける箇所が見つからなければ、`ask` はそう伝えます。
- **オプションのエンドツーエンド暗号化クラウドコピー:** AES-256-GCM で手元のマシン上で暗号化し、自分が所有する保管庫 (vault) に保存します。
- **技術系にも非技術系にも対応:** コードリポジトリだけでなく、メール、営業、業務運営、学習用のフォルダーでも、AI エージェントが操作するなら使えます。

> **v1.0.0** (MIT). See [English README](../../README.md) or [Español](README.es.md) for the latest v1.0.0 features (desktop app, team server, OAMF, privacy & AEPD).

---

## クイックスタート (2 分)

Python 3.10 以上と Git が必要です。エンジンは certeza を `~/certeza` または `$CERTEZA_HOME` から探します。

**Linux と macOS**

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

別の場所にクローンした場合は、`CERTEZA_HOME` にそのフォルダーを設定してください。オプションとして、クローンしたフォルダー内で `python -m pip install -e ".[cloud,docs]"` を実行すると、`certeza` コマンドに加えて、クラウド保管庫と PDF/Excel/Word のインデックス作成が使えるようになります。

`montar` はプロジェクトに `memoria/` を作成し、`AGENTS.md` に管理用のセクションを追加し、セッション開始時にエージェントがメモリを読み込むようにフックをインストールします。それ以降はエージェントが自分でメモリを読み書きします。ただのファイルなので、あなたが直接編集してもかまいません。

---

## 保存する内容

| ファイル | 用途 | 上限 |
| --- | --- | --- |
| `memoria/estado.md` | 進行中の作業と次にやること。追記ではなく書き直します。 | 4 KB |
| `memoria/lecciones.md` | ユーザーからの指摘。1 件につき日付付きの 1 行。 | 3 KB |
| `memoria/decisiones.jsonl` | 決定事項と、却下した案。追記のみ。`supersede` で現行の決定を置き換えます。 | なし |
| `memoria/notas/*.md` | 残しておく価値のある事実。それぞれに `confirmada:` (日付) と `fuente:` (出典) を付けます。 | なし |
| `AGENTS.md` + 状態 + 教訓 | 起動時にエージェントが読み込むもの。 | 合計 12 KB |

検索はローカルで行います。BM25 を使った SQLite FTS5、言語共通の同義語とプロジェクト固有の同義語、そして置き換えられた決定が現行の決定より上位に来ないようにする決定チェーンを組み合わせています。オプションのセマンティック層 (`certeza.py instalar-semantico`) を入れると、ONNX の埋め込みモデルとリランカー (`snowflake-arctic-embed-m-v2.0` と `gte-multilingual-reranker-base`、どちらも Apache-2.0) が追加されます。これらはサーバーなしで、1 テキストずつ実行されます。

---

## ベンチマーク

`evaluar.py` は実際の `ask` の処理をそのまま実行します。期待される正解を見ずに最初の回答を取り、それを採点します。**回答** は、最初の文書が正しい文書で、その箇所に期待される値が含まれ、置き換え済みの古い値が混ざっていないことを意味します。**回答控え** は、答えのない質問のうち `ask` が正しく何も返さなかった割合です。

| テストセット | 質問数 | 回答 | 回答控え |
| --- | --- | --- | --- |
| 標準 (物流と事務管理。このシステムを作った分野) | 38 (回答可能 32 + 回答不能 6) | 87.5% | 100% |
| 開発用試験 (オンラインショップ。リポジトリ内にあり、非公開ではない) | 12 (10 + 2) | 100% | 100% |
| 過学習対策 (新しい 6 分野、紛らわしいメモ 100 件) | 60 (48 + 12) | 83.3% | 100% |
| 横断 (合成プロジェクト 5 件にまたがる `ask-todos`) | 10 (8 + ひっかけ 2) | 100% | 100% |
| 外部ホールドアウト (リフォームと土木工事) | 36 (30 + 6) | 90.0% | 100% |
| **難関** (`--duro`: 架空の大規模プロジェクト 2 件、433 セクション、決定 48 件) | 103 (77 + 26) | 74.0% | 92.3% |

再現するには `python evaluar.py --benchmark --anti-overfit --federado` を実行してください (1 つずつ実行すること)。外部ホールドアウトは、誰もそれに合わせて調整できないよう、リポジトリの外に置いた非公開の JSON です。自分で試すには、`CERTEZA_EXAMEN_EXTERNO` に自分のファイルを指定してください。形式は `python evaluar.py --help` に載っています。

**これらの数字は慎重に読んでください。** これは合成された、整ったメモリから得た結果です。実際のメモリはもっと雑然としています。メモは質問と違う言葉を使い、顧客をまたいで同じ名前が出てきて、事実は古くなっていきます。実際のプロジェクトでは正答率は下がり、外れの多くは、メモと 1 語も共有しない言い換えの質問です。設計上の方針は **でっち上げるより回答を控える** ことです。自信満々に述べられた誤答は、「見つかりませんでした。代わりにこちらを確認してください」よりも高くつきます。

---

## 設計

**`mem.py` が持ち運べる 1 ファイルである理由。** 各プロジェクトは `memoria/mem.py` にエンジンのコピーを持っています。そのため、Python があればインストール作業なしでどのマシンでも動き、クラウドのサンドボックスや CI でも使えます。マスターコピーはこのリポジトリにあり、`python certeza.py propagar` で登録済みのすべてのプロジェクトを更新します。エンジンがクラウド経由で同期されることはありません。移動するのはデータだけで、コードは常にこのテンプレートから来ます。

**暗号化クラウドの仕組み (`certeza.py nube ...`)。** パッケージに含めるのは、`memoria/` と指定したフォルダーにあるデータファイル (`.md`、`.jsonl`、`.json`、`.txt`、`.csv`) だけです。パッケージは手元のマシン上で AES-256-GCM により暗号化されます。鍵は `~/.certeza/nube.json` に保存されたランダムな 32 バイトの鍵、または scrypt で強化した長いパスフレーズです。ヘッダー (プロジェクト、リビジョン、親、マニフェストのダイジェスト) は認証されるため、別のプロジェクトのパッケージや改ざんされたパッケージは、ローカルが何も変わる前に拒否されます。アップロードはそれぞれ親を明記した変更不可のリビジョンです。2 台のマシンが同時にアップロードすると目に見える分岐ができ、次の同期でマージされます。内容が食い違うファイルは、解決するまで `memoria/.mem/conflictos/` に退避されます。保存先は、**非公開** リポジトリの GitHub Releases か、Cloudflare R2 のような S3 互換バケットです。certeza はアップロード前に保管庫が非公開であることを確認し、秘密情報らしきものを見つけた場合はアップロードを保留します。鍵を失うとクラウドのコピーは読めなくなります。これは意図した設計です。

**非技術系のプロジェクトでも使える理由。** コードもテストも GitHub も必要ありません。顧客メールや学習メモのフォルダーでも、同じ状態ファイル、教訓、決定事項、検索が使えます。記録の管理はエージェントが行います。タスクの終わりに状態を書き直し、決定事項を理由とともに記録し、何かを決め直す前にメモリに問い合わせます。

**その他の保証。**

- マシンの外に出るもの: 何もありません。例外は `instalar-semantico` (バージョンを固定したモデルをダウンロード)、`nube` (暗号化したパッケージを自分の保管庫へ)、`automejora.py mejorar` (選んだモデルに指示を送信し、そのことを事前に知らせます)、そしてオプションの `memoria/sincronizar.sh` フック (平文の push を、`gh` が非公開と確認した GitHub リポジトリにだけ、しかも `mem.py lint --fast` が通った後にだけ行う) です。
- 並行処理: OS のファイルロック、アトミックな書き込み、並行するチャット向けの冪等な受信箱。
- 繰り返されるミスには、説明を書き足すのではなくロックをかけます。テスト、フック、または `.automejora/candados.json` のルールです。

---

## リポジトリ構成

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

個人的な設定 (言語、ローカルパス、ツール) は Git の外にある `~/.certeza/reglas-personales.md` に書きます。`certeza.py propagar-reglas` が、エージェントのグローバル指示ファイルの汎用ルールの後ろにそれを追記します。

---

## コントリビューションとセキュリティ

[CONTRIBUTING.md](../../CONTRIBUTING.md) と [SECURITY.md](../../SECURITY.md) を参照してください。ライセンスは [MIT License](../../LICENSE) です。
