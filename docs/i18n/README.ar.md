# certeza

[English](../../README.md) · [Español](README.es.md) · [中文](README.zh.md) · [हिन्दी](README.hi.md) · [Português](README.pt.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Русский](README.ru.md) · **العربية**

ذاكرة مشاريع محلية أولًا لوكلاء الذكاء الاصطناعي (Claude Code وCodex وAntigravity وأي وكيل يستطيع تشغيل Python).
تحفظ ما يعرفه المشروع في ملفات نصية عادية داخل المشروع نفسه، وتجيب عن الأسئلة بالجملة نفسها التي تحمل الإجابة، و**تمتنع عن الإجابة بدلًا من التخمين** عندما لا تحتوي الذاكرة على الإجابة.

- **ملفات عادية يمكنك قراءتها ومقارنتها بـ diff:** ‏Markdown للحالة والدروس والملاحظات، وJSONL للقرارات، وفهرس SQLite محلي يمكن إعادة بنائه في أي وقت.
- **0 اعتماديات إلزامية:** المحرك ملف Python واحد يعمل بالمكتبة القياسية فقط.
- **0 خوادم تعمل باستمرار:** كل ميزة عبارة عن أمر قصير أو خطاف (hook) للوكيل.
- **استرجاع يقدّم الامتناع أولًا:** إذا لم يوجد مقطع يربط الكلمات التي سألت عنها، فإن `ask` يقول ذلك صراحة.
- **نسخة سحابية اختيارية مشفّرة من طرف إلى طرف:** ‏AES-256-GCM، يتم التشفير على جهازك، وتُحفظ في خزنة تملكها أنت.
- **مشاريع تقنية وغير تقنية:** مستودعات الشيفرة، وكذلك مجلدات البريد الإلكتروني أو المبيعات أو العمليات أو الدراسة، ما دام وكيل ذكاء اصطناعي يعمل عليها.

> **v1.0.0** (MIT). See [English README](../../README.md) or [Español](README.es.md) for the latest v1.0.0 features (desktop app, team server, OAMF, privacy & AEPD).

---

## البدء السريع (دقيقتان)

تحتاج إلى Python 3.10+ وGit. يبحث المحرك عن certeza في `~/certeza` أو في `$CERTEZA_HOME`.

**Linux وmacOS**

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

إذا استنسخت المستودع في مكان آخر، فاضبط `CERTEZA_HOME` على ذلك المجلد. اختياري: تشغيل `python -m pip install -e ".[cloud,docs]"` داخل النسخة المستنسخة يضيف الأمر `certeza`، إضافة إلى الخزنة السحابية وفهرسة ملفات PDF وExcel وWord.

ينشئ `montar` المجلد `memoria/` في مشروعك، ويضيف قسمًا مُدارًا إلى `AGENTS.md`، ويثبّت خطافات حتى يحمّل الوكيل الذاكرة عند بدء كل جلسة. ومن بعدها يقرأ الوكيل الذاكرة ويكتب فيها بنفسه؛ ويمكنك أنت أيضًا ذلك، فهي مجرد ملفات.

---

## ما الذي تحفظه

| الملف | الغرض | الحد |
| --- | --- | --- |
| `memoria/estado.md` | ما هو قيد التنفيذ وما الخطوة التالية. يُعاد كتابته بالكامل ولا يُضاف إليه. | 4 KB |
| `memoria/lecciones.md` | تصحيحات المستخدم، سطر واحد مؤرَّخ لكل تصحيح. | 3 KB |
| `memoria/decisiones.jsonl` | القرارات وما تم استبعاده. إضافة فقط؛ والأمر `supersede` يستبدل القرار الساري. | بلا حد |
| `memoria/notas/*.md` | حقائق تستحق الحفظ، لكل منها `confirmada:` (التاريخ) و`fuente:` (المصدر). | بلا حد |
| `AGENTS.md` + الحالة + الدروس | ما يحمّله الوكيل عند البدء. | 12 KB إجمالًا |

البحث محلي: ‏SQLite FTS5 مع BM25، ومرادفات لغوية عامة إلى جانب مرادفات خاصة بكل مشروع، وسلاسل قرارات تضمن ألّا يتغلب قرار مُستبدَل أبدًا على القرار الساري. وتضيف طبقة دلالية اختيارية (`certeza.py instalar-semantico`) نموذج تضمين ONNX ومعيد ترتيب (`snowflake-arctic-embed-m-v2.0` و`gte-multilingual-reranker-base`، وكلاهما بترخيص Apache-2.0)، يعملان على نص واحد في كل مرة ومن دون خادم.

---

## المقاييس

يشغّل `evaluar.py` مسار `ask` الحقيقي: يأخذ الإجابة الأولى دون النظر إلى الحل المتوقع، ثم يقيّمها. **الإجابة** تعني أن المستند الأول هو الصحيح، وأن مقطعه يحتوي على القيمة المتوقعة، وأنه لم تتسرّب إليه أي قيمة مُستبدَلة. **الامتناع** يعني نسبة الأسئلة التي لا إجابة لها والتي لم يُرجع فيها `ask` شيئًا، كما ينبغي.

| المجموعة | الأسئلة | الإجابة | الامتناع |
| --- | --- | --- | --- |
| القياسية (اللوجستيات والإدارة، المجال الذي بُني عليه النظام) | 38 (32 قابلة للإجابة + 6 غير قابلة للإجابة) | 87.5% | 100% |
| اختبار التطوير (متجر إلكتروني؛ موجود في المستودع وليس سريًا) | 12 (10 + 2) | 100% | 100% |
| مكافحة الإفراط في التخصيص (6 مجالات جديدة، 100 ملاحظة مشتِّتة) | 60 (48 + 12) | 83.3% | 100% |
| الموحَّدة (`ask-todos` عبر 5 مشاريع اصطناعية) | 10 (8 + 2 فخّان) | 100% | 100% |
| المجموعة الخارجية المحجوبة (الترميم والأشغال المدنية) | 36 (30 + 6) | 90.0% | 100% |
| **الصعبة** (`--duro`: مشروعان خياليان كبيران، 433 قسمًا، 48 قرارًا) | 103 (77 + 26) | 74.0% | 92.3% |

لإعادة النتائج: `python evaluar.py --benchmark --anti-overfit --federado` (شغّلها واحدة تلو الأخرى). المجموعة الخارجية المحجوبة ملف JSON خاص محفوظ خارج المستودع حتى لا يضبط أحد النظام على مقاسها؛ ولتشغيل مجموعتك الخاصة، وجّه `CERTEZA_EXAMEN_EXTERNO` إلى ملفك. وتجد صيغته في `python evaluar.py --help`.

**اقرأ هذه الأرقام بحذر.** فهي ناتجة عن ذاكرات اصطناعية مرتّبة. أما الذاكرات الحقيقية فأكثر فوضى: تستخدم الملاحظات كلمات مختلفة عن كلمات السؤال، وتتكرر الأسماء بين العملاء، وتتقادم الحقائق. في المشاريع الحقيقية تكون نسبة الإصابة أقل، ومعظم الإخفاقات أسئلة أُعيدت صياغتها ولا تشترك في أي كلمة مع الملاحظة. والخيار التصميمي هو **الامتناع بدلًا من الاختلاق**: فالإجابة الخاطئة التي تُقال بثقة تكلّف أكثر من "لم يُعثر على شيء، انظر هنا بدلًا من ذلك".

---

## التصميم

**لماذا `mem.py` ملف واحد قابل للنقل.** يحمل كل مشروع نسخته الخاصة من المحرك في `memoria/mem.py`، ولذلك يعمل على أي جهاز فيه Python دون خطوة تثبيت، بما في ذلك بيئات الحماية السحابية وأنظمة CI. تقع النسخة الرئيسية في هذا المستودع، ويحدّث الأمر `python certeza.py propagar` كل المشاريع المسجّلة. لا يُزامَن المحرك أبدًا عبر السحابة: البيانات وحدها هي التي تنتقل، أما الشيفرة فتأتي دائمًا من هذا القالب.

**كيف تعمل السحابة المشفّرة (`certeza.py nube ...`).** لا تُحزَم إلا ملفات البيانات (`.md` و`.jsonl` و`.json` و`.txt` و`.csv`) من `memoria/` ومن المجلدات التي تحددها. تُشفَّر الحزمة على جهازك باستخدام AES-256-GCM، بمفتاح عشوائي طوله 32 بايت مخزَّن في `~/.certeza/nube.json` (أو بعبارة مرور طويلة تُقوّى باستخدام scrypt). الترويسة (المشروع، المراجعة، الآباء، بصمة البيان) موثَّقة، لذا تُرفض الحزمة القادمة من مشروع آخر أو الحزمة المعبوث بها قبل أن يتغير أي شيء محليًا. كل رفع هو مراجعة غير قابلة للتعديل تسمّي آباءها؛ وإذا رفع جهازان في الوقت نفسه تنشأ فروع ظاهرة تدمجها المزامنة التالية، وتُحفظ الملفات المختلفة جانبًا في `memoria/.mem/conflictos/` إلى أن تحسم أمرها. الواجهات الخلفية المدعومة هي GitHub Releases في مستودع **خاص** أو حاوية متوافقة مع S3 مثل Cloudflare R2؛ ويتحقق certeza من أن الخزنة خاصة قبل الرفع، ويوقف الرفع إذا رأى شيئًا يشبه سرًا. إذا فقدت المفتاح تصبح النسخة السحابية غير قابلة للقراءة، وهذا مقصود في التصميم.

**لماذا تصلح للمشاريع غير التقنية.** لا شيء فيها يتطلب شيفرة أو اختبارات أو GitHub. مجلد رسائل العملاء أو ملاحظات الدراسة يحصل على ملف الحالة نفسه والدروس والقرارات والبحث نفسه. ويتولى الوكيل مهمة التدوين: يعيد كتابة الحالة في نهاية كل مهمة، ويسجّل القرارات مع أسبابها، ويسأل الذاكرة قبل أن يعيد اتخاذ قرار ما.

**ضمانات أخرى.**

- ما يغادر جهازك: لا شيء، باستثناء `instalar-semantico` (ينزّل نماذج بإصدارات مثبّتة)، و`nube` (حزم مشفّرة إلى خزنتك)، و`automejora.py mejorar` (يرسل تعليماتك إلى النموذج الذي تختاره، مع إعلان ذلك مسبقًا)، والخطاف الاختياري `memoria/sincronizar.sh` (دفع push بنص عادي فقط إلى مستودع GitHub يؤكد `gh` أنه خاص، وفقط بعد نجاح `mem.py lint --fast`).
- التزامن: أقفال ملفات نظام التشغيل، وكتابة ذرّية، وصندوق وارد متساوي القوة (idempotent) للمحادثات المتوازية.
- الأخطاء المتكررة تحصل على قفل لا على مزيد من النص: اختبار، أو خطاف، أو قاعدة في `.automejora/candados.json`.

---

## بنية المستودع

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

التفضيلات الشخصية (اللغة، والمسارات المحلية، والأدوات) توضع في `~/.certeza/reglas-personales.md` خارج Git؛ ويضيفها الأمر `certeza.py propagar-reglas` بعد القواعد العامة في ملفات التعليمات العامة لوكلائك.

---

## المساهمة والأمان

راجع [CONTRIBUTING.md](../../CONTRIBUTING.md) و[SECURITY.md](../../SECURITY.md). مرخّص بموجب [رخصة MIT](../../LICENSE).
