# certeza

[English](../../README.md) · [Español](README.es.md) · [中文](README.zh.md) · [हिन्दी](README.hi.md) · [Português](README.pt.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [日本語](README.ja.md) · **한국어** · [Русский](README.ru.md) · [العربية](README.ar.md)

AI 에이전트(Claude Code, Codex, Antigravity, 그리고 Python을 실행할 수 있는 모든 에이전트)를 위한 로컬 우선 프로젝트 메모리입니다.
프로젝트가 아는 내용을 프로젝트 안의 일반 파일에 보관하고, 질문에는 답이 담긴 바로 그 문장으로 답합니다. 메모리에 답이 없으면 **추측하는 대신 답변을 보류합니다**.

- **읽고 diff로 비교할 수 있는 일반 파일:** 상태, 교훈, 메모는 Markdown, 결정 사항은 JSONL, 그리고 언제든 다시 만들 수 있는 로컬 SQLite 인덱스.
- **필수 의존성 0개:** 엔진은 표준 라이브러리만으로 동작하는 Python 파일 하나입니다.
- **상주 서버 0개:** 모든 기능은 짧은 명령어나 에이전트 훅입니다.
- **답변 보류를 우선하는 검색:** 질문한 단어들을 이어 주는 구절이 없으면 `ask`는 그렇다고 말합니다.
- **선택 사항인 종단 간 암호화 클라우드 사본:** AES-256-GCM으로 내 컴퓨터에서 암호화하고, 내가 소유한 금고(vault)에 저장합니다.
- **기술 프로젝트와 비기술 프로젝트 모두:** 코드 저장소는 물론 이메일, 영업, 운영, 학습 폴더도 AI 에이전트가 다룬다면 사용할 수 있습니다.

> **v1.0.0** (MIT). See [English README](../../README.md) or [Español](README.es.md) for the latest v1.0.0 features (desktop app, team server, OAMF, privacy & AEPD).

---

## 빠른 시작 (2분)

Python 3.10 이상과 Git이 필요합니다. 엔진은 `~/certeza` 또는 `$CERTEZA_HOME`에서 certeza를 찾습니다.

**Linux 및 macOS**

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

다른 위치에 클론했다면 `CERTEZA_HOME`을 그 폴더로 설정하세요. 선택 사항: 클론한 폴더 안에서 `python -m pip install -e ".[cloud,docs]"`를 실행하면 `certeza` 명령어와 함께 클라우드 금고, PDF/Excel/Word 인덱싱 기능이 추가됩니다.

`montar`는 프로젝트에 `memoria/`를 만들고, `AGENTS.md`에 관리용 섹션을 추가하며, 세션이 시작될 때 에이전트가 메모리를 불러오도록 훅을 설치합니다. 그 뒤로는 에이전트가 메모리를 직접 읽고 씁니다. 그냥 파일이므로 여러분도 직접 다룰 수 있습니다.

---

## 저장하는 내용

| 파일 | 용도 | 한도 |
| --- | --- | --- |
| `memoria/estado.md` | 진행 중인 일과 다음에 할 일. 덧붙이지 않고 새로 씁니다. | 4 KB |
| `memoria/lecciones.md` | 사용자의 수정 지시. 한 건당 날짜가 붙은 한 줄. | 3 KB |
| `memoria/decisiones.jsonl` | 결정 사항과 폐기한 안. 추가만 가능하며, `supersede`로 현재 결정을 대체합니다. | 없음 |
| `memoria/notas/*.md` | 보관할 가치가 있는 사실. 각각 `confirmada:`(날짜)와 `fuente:`(출처)를 붙입니다. | 없음 |
| `AGENTS.md` + 상태 + 교훈 | 시작할 때 에이전트가 불러오는 내용. | 합계 12 KB |

검색은 로컬에서 이루어집니다. BM25를 쓰는 SQLite FTS5, 언어 공통 동의어와 프로젝트별 동의어, 그리고 대체된 결정이 현재 결정을 절대 이기지 못하게 하는 결정 체인을 사용합니다. 선택 사항인 시맨틱 계층(`certeza.py instalar-semantico`)을 설치하면 ONNX 임베딩 모델과 리랭커(`snowflake-arctic-embed-m-v2.0`와 `gte-multilingual-reranker-base`, 둘 다 Apache-2.0)가 추가되며, 서버 없이 한 번에 텍스트 하나씩 실행됩니다.

---

## 벤치마크

`evaluar.py`는 실제 `ask` 흐름을 그대로 실행합니다. 기대 정답을 보지 않고 첫 번째 답을 받아 채점합니다. **정답**은 첫 번째 문서가 올바른 문서이고, 그 구절에 기대한 값이 들어 있으며, 대체된 옛 값이 섞여 들어오지 않았다는 뜻입니다. **답변 보류**는 답할 수 없는 질문 가운데 `ask`가 올바르게 아무것도 돌려주지 않은 비율입니다.

| 테스트 세트 | 질문 수 | 정답 | 답변 보류 |
| --- | --- | --- | --- |
| 표준 (물류와 행정, 이 시스템을 만든 분야) | 38 (답변 가능 32 + 답변 불가 6) | 87.5% | 100% |
| 개발용 시험 (온라인 쇼핑몰, 저장소에 포함되어 있으며 비공개 아님) | 12 (10 + 2) | 100% | 100% |
| 과적합 방지 (새 분야 6개, 방해용 메모 100개) | 60 (48 + 12) | 83.3% | 100% |
| 연합 (합성 프로젝트 5개에 걸친 `ask-todos`) | 10 (8 + 함정 2) | 100% | 100% |
| 외부 홀드아웃 (리모델링과 토목 공사) | 36 (30 + 6) | 90.0% | 100% |
| **고난도** (`--duro`: 가상의 대형 프로젝트 2개, 섹션 433개, 결정 48개) | 103 (77 + 26) | 74.0% | 92.3% |

`python evaluar.py --benchmark --anti-overfit --federado`로 재현할 수 있습니다(한 번에 하나씩 실행하세요). 외부 홀드아웃은 누구도 여기에 맞춰 조정하지 못하도록 저장소 밖에 둔 비공개 JSON입니다. 직접 실행하려면 `CERTEZA_EXAMEN_EXTERNO`를 여러분의 파일로 지정하세요. 형식은 `python evaluar.py --help`에 나와 있습니다.

**이 수치는 주의해서 읽어 주세요.** 이는 합성된, 깔끔하게 정리된 메모리에서 나온 결과입니다. 실제 메모리는 훨씬 어수선합니다. 메모는 질문과 다른 단어를 쓰고, 고객마다 같은 이름이 반복되며, 사실은 시간이 지나면 낡습니다. 실제 프로젝트에서는 적중률이 더 낮고, 놓친 질문 대부분은 메모와 단어를 하나도 공유하지 않는 바꿔 말한 질문입니다. 설계 원칙은 **지어내기보다 답변을 보류하는 것**입니다. 자신 있게 말한 오답은 "찾지 못했습니다. 대신 여기를 확인하세요"보다 비용이 큽니다.

---

## 설계

**`mem.py`가 이식 가능한 단일 파일인 이유.** 각 프로젝트는 `memoria/mem.py`에 엔진 사본을 직접 가지고 있습니다. 그래서 Python만 있으면 설치 단계 없이 어느 컴퓨터에서나 동작하며, 클라우드 샌드박스와 CI에서도 마찬가지입니다. 마스터 사본은 이 저장소에 있고, `python certeza.py propagar`가 등록된 모든 프로젝트를 갱신합니다. 엔진은 절대 클라우드로 동기화되지 않습니다. 오가는 것은 데이터뿐이고, 코드는 항상 이 템플릿에서 옵니다.

**암호화 클라우드의 동작 방식 (`certeza.py nube ...`).** `memoria/`와 지정한 폴더의 데이터 파일(`.md`, `.jsonl`, `.json`, `.txt`, `.csv`)만 패키지로 묶습니다. 패키지는 내 컴퓨터에서 AES-256-GCM으로 암호화되며, 키는 `~/.certeza/nube.json`에 저장된 무작위 32바이트 키이거나 scrypt로 강화한 긴 패스프레이즈입니다. 헤더(프로젝트, 리비전, 부모, 매니페스트 다이제스트)는 인증되므로, 다른 프로젝트의 패키지나 변조된 패키지는 로컬에서 무엇이든 바뀌기 전에 거부됩니다. 업로드는 각각 부모를 명시한 변경 불가능한 리비전입니다. 두 컴퓨터가 동시에 업로드하면 눈에 보이는 분기가 생기고 다음 동기화 때 병합되며, 내용이 다른 파일은 해결할 때까지 `memoria/.mem/conflictos/`에 따로 보관됩니다. 백엔드는 **비공개** 저장소의 GitHub Releases 또는 Cloudflare R2 같은 S3 호환 버킷입니다. certeza는 업로드 전에 금고가 비공개인지 확인하고, 비밀 정보처럼 보이는 것이 있으면 업로드를 보류합니다. 키를 잃어버리면 클라우드 사본은 읽을 수 없습니다. 의도된 설계입니다.

**비기술 프로젝트에서도 동작하는 이유.** 코드도, 테스트도, GitHub도 필요 없습니다. 고객 이메일이나 학습 메모 폴더도 똑같은 상태 파일, 교훈, 결정 사항, 검색을 갖습니다. 기록 관리는 에이전트가 맡습니다. 작업이 끝나면 상태를 새로 쓰고, 결정 사항을 이유와 함께 기록하며, 무언가를 다시 결정하기 전에 메모리에 물어봅니다.

**그 밖의 보장.**

- 내 컴퓨터 밖으로 나가는 것: 없습니다. 예외는 `instalar-semantico`(버전이 고정된 모델 다운로드), `nube`(암호화된 패키지를 내 금고로 전송), `automejora.py mejorar`(내가 고른 모델에 지시 사항을 보내며, 이를 미리 알림), 그리고 선택 사항인 `memoria/sincronizar.sh` 훅(평문 push를 `gh`가 비공개로 확인한 GitHub 저장소에만, 그리고 `mem.py lint --fast`를 통과한 뒤에만 수행)입니다.
- 동시성: OS 파일 잠금, 원자적 쓰기, 병렬 채팅을 위한 멱등 수신함.
- 반복되는 실수에는 글을 더 쓰는 대신 잠금을 겁니다. 테스트, 훅, 또는 `.automejora/candados.json`의 규칙입니다.

---

## 저장소 구조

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

개인 설정(언어, 로컬 경로, 도구)은 Git 밖의 `~/.certeza/reglas-personales.md`에 둡니다. `certeza.py propagar-reglas`가 이를 에이전트 전역 지침 파일의 일반 규칙 뒤에 덧붙입니다.

---

## 기여와 보안

[CONTRIBUTING.md](../../CONTRIBUTING.md)와 [SECURITY.md](../../SECURITY.md)를 참고하세요. [MIT License](../../LICENSE)로 배포됩니다.
