# certeza

[English](../../README.md) · [Español](README.es.md) · [中文](README.zh.md) · [हिन्दी](README.hi.md) · [Português](README.pt.md) · **Français** · [Deutsch](README.de.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Русский](README.ru.md) · [العربية](README.ar.md)

Une mémoire de projet locale pour les agents d'IA (Claude Code, Codex, Antigravity et tout agent capable d'exécuter Python).
Elle conserve ce que sait un projet dans des fichiers texte simples, à l'intérieur du projet, répond aux questions avec la phrase exacte qui contient la réponse et **s'abstient plutôt que de deviner** quand la mémoire ne la contient pas.

- **Des fichiers texte simples, lisibles et comparables :** Markdown pour l'état, les leçons et les notes, JSONL pour les décisions, et un index SQLite local que l'on peut reconstruire à tout moment.
- **0 dépendance obligatoire :** le moteur est un seul fichier Python qui fonctionne avec la seule bibliothèque standard.
- **0 serveur résident :** chaque fonction est une commande courte ou un hook de l'agent.
- **Une recherche qui privilégie l'abstention :** si aucun passage ne relie les mots de votre question, `ask` le dit.
- **Copie optionnelle dans le cloud, chiffrée de bout en bout :** AES-256-GCM, chiffrée sur votre machine et stockée dans un coffre qui vous appartient.
- **Projets techniques et non techniques :** des dépôts de code, mais aussi des dossiers d'e-mails, de ventes, d'opérations ou d'études, du moment qu'un agent d'IA s'en occupe.

> Statut : première version open source. Le code, les messages de la ligne de commande et les modèles sont surtout en espagnol ; la documentation est d'abord rédigée en anglais.

---

## Démarrage rapide (2 minutes)

Il vous faut Python 3.10+ et Git. Le moteur cherche certeza dans `~/certeza` ou dans `$CERTEZA_HOME`.

**Linux et macOS**

```bash
git clone https://github.com/<owner>/certeza.git ~/certeza
python3 ~/certeza/certeza.py montar ~/path/to/your-project     # "montar" = set up
cd ~/path/to/your-project
python3 memoria/mem.py arranque                               # boot summary: state, lessons, warnings
python3 memoria/mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python3 memoria/mem.py ask "which database do we use?"
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/<owner>/certeza.git $HOME\certeza
python $HOME\certeza\certeza.py montar C:\path\to\your-project
cd C:\path\to\your-project
python memoria\mem.py arranque
python memoria\mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python memoria\mem.py ask "which database do we use?"
```

Si vous clonez ailleurs, définissez `CERTEZA_HOME` sur ce dossier. Optionnel : `python -m pip install -e ".[cloud,docs]"` dans le clone ajoute une commande `certeza`, ainsi que le coffre cloud et l'indexation des fichiers PDF, Excel et Word.

`montar` crée `memoria/` dans votre projet, ajoute une section gérée à `AGENTS.md` et installe des hooks pour que l'agent charge la mémoire au début de chaque session. Ensuite, l'agent lit et écrit la mémoire lui-même ; vous aussi, ce ne sont que des fichiers.

---

## Ce qui est conservé

| Fichier | Rôle | Limite |
| --- | --- | --- |
| `memoria/estado.md` | Ce qui est en cours et ce qui vient ensuite. Réécrit, pas complété au fil de l'eau. | 4 Ko |
| `memoria/lecciones.md` | Les corrections de l'utilisateur, une ligne datée chacune. | 3 Ko |
| `memoria/decisiones.jsonl` | Les décisions et ce qui a été écarté. Ajout seulement ; `supersede` remplace la décision en vigueur. | aucune |
| `memoria/notas/*.md` | Les faits utiles à garder, chacun avec `confirmada:` (date) et `fuente:` (source). | aucune |
| `AGENTS.md` + état + leçons | Ce que l'agent charge au démarrage. | 12 Ko au total |

La recherche est locale : SQLite FTS5 avec BM25, des synonymes génériques de la langue plus des synonymes propres à chaque projet, et des chaînes de décisions pour qu'une décision remplacée ne l'emporte jamais sur celle en vigueur. Une couche sémantique optionnelle (`certeza.py instalar-semantico`) ajoute un modèle d'embeddings et un reranker ONNX (`snowflake-arctic-embed-m-v2.0` et `gte-multilingual-reranker-base`, tous deux sous licence Apache-2.0), qui traitent un texte à la fois, sans serveur.

---

## Benchmarks

`evaluar.py` exécute le vrai parcours de `ask` : il prend sa première réponse, sans regarder la solution attendue, et la note. **Réponse** signifie que le premier document est le bon, que son passage contient la valeur attendue et qu'aucune valeur remplacée ne s'y glisse. **Abstention** désigne la part des questions sans réponse possible pour lesquelles `ask` n'a, à juste titre, rien renvoyé.

| Batterie | Questions | Réponse | Abstention |
| --- | --- | --- | --- |
| Standard (logistique et administration, le domaine sur lequel le système a été construit) | 38 (32 avec réponse + 6 sans réponse) | 87,5 % | 100 % |
| Examen de développement (boutique en ligne ; dans le dépôt, non secret) | 12 (10 + 2) | 100 % | 100 % |
| Anti-surapprentissage (6 nouveaux domaines, 100 notes leurres) | 60 (48 + 12) | 83,3 % | 100 % |
| Fédérée (`ask-todos` sur 5 projets synthétiques) | 10 (8 + 2 pièges) | 100 % | 100 % |
| Examen externe réservé (rénovation et génie civil) | 36 (30 + 6) | 90,0 % | 100 % |
| **Difficile** (`--duro` : 2 grands projets fictifs, 433 sections, 48 décisions) | 103 (77 + 26) | 74,0 % | 92,3 % |

Pour reproduire : `python evaluar.py --benchmark --anti-overfit --federado` (une batterie à la fois). L'examen externe réservé est un JSON privé conservé hors du dépôt pour que personne n'ajuste le système dessus ; faites pointer `CERTEZA_EXAMEN_EXTERNO` vers votre propre fichier pour en lancer un. Son format est décrit dans `python evaluar.py --help`.

**Lisez ces chiffres avec prudence.** Ils proviennent de mémoires synthétiques et bien rangées. Les vraies mémoires sont plus désordonnées : les notes n'emploient pas les mêmes mots que la question, les noms se répètent d'un client à l'autre et les faits deviennent obsolètes. Sur de vrais projets, le taux de réussite est plus bas, et la plupart des échecs sont des questions reformulées qui n'ont aucun mot en commun avec la note. Le choix de conception est de **s'abstenir plutôt qu'inventer** : une réponse fausse donnée avec assurance coûte plus cher qu'un « introuvable, regardez plutôt ici ».

---

## Conception

**Pourquoi `mem.py` est un seul fichier portable.** Chaque projet emporte sa propre copie du moteur dans `memoria/mem.py` ; il fonctionne donc sur n'importe quelle machine dotée de Python, sans installation, y compris dans les bacs à sable cloud et en intégration continue. La copie maîtresse se trouve dans ce dépôt et `python certeza.py propagar` met à jour tous les projets enregistrés. Le moteur n'est jamais synchronisé via le cloud : seules les données voyagent, le code vient toujours de ce modèle.

**Fonctionnement du cloud chiffré (`certeza.py nube ...`).** Seuls les fichiers de données (`.md`, `.jsonl`, `.json`, `.txt`, `.csv`) de `memoria/` et des dossiers que vous indiquez sont empaquetés. Le paquet est chiffré sur votre machine avec AES-256-GCM, à l'aide d'une clé aléatoire de 32 octets stockée dans `~/.certeza/nube.json` (ou d'une longue phrase secrète renforcée par scrypt). L'en-tête (projet, révision, révisions parentes, empreinte du manifeste) est authentifié : un paquet provenant d'un autre projet ou altéré est rejeté avant toute modification locale. Chaque envoi est une révision immuable qui nomme ses parents ; deux machines qui envoient en même temps créent des branches visibles que la synchronisation suivante fusionne, et les fichiers divergents sont mis de côté dans `memoria/.mem/conflictos/` jusqu'à ce que vous les résolviez. Les destinations de stockage sont GitHub Releases sur un dépôt **privé** ou un bucket compatible S3 comme Cloudflare R2 ; certeza vérifie que le coffre est privé avant l'envoi et le bloque s'il repère quelque chose qui ressemble à un secret. Si vous perdez la clé, la copie cloud est illisible, et c'est voulu.

**Pourquoi cela fonctionne pour les projets non techniques.** Rien n'exige de code, de tests ni GitHub. Un dossier d'e-mails clients ou de notes d'étude reçoit le même fichier d'état, les mêmes leçons, décisions et la même recherche. L'agent tient les comptes : il réécrit l'état à la fin d'une tâche, consigne les décisions avec leurs raisons et interroge la mémoire avant de redécider quelque chose.

**Autres garanties.**

- Ce qui quitte votre machine : rien, sauf `instalar-semantico` (télécharge des modèles à version figée), `nube` (paquets chiffrés vers votre coffre), `automejora.py mejorar` (envoie vos instructions au modèle de votre choix, en l'annonçant au préalable) et le hook optionnel `memoria/sincronizar.sh` (push en texte clair uniquement vers un dépôt GitHub que `gh` confirme comme privé, et seulement après la réussite de `mem.py lint --fast`).
- Concurrence : verrous de fichiers du système d'exploitation, écritures atomiques et une boîte de réception idempotente pour les discussions en parallèle.
- Les erreurs répétées reçoivent un verrou, pas davantage de texte : un test, un hook ou une règle dans `.automejora/candados.json`.

---

## Organisation du dépôt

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

Les préférences personnelles (langue, chemins locaux, outils) vont dans `~/.certeza/reglas-personales.md`, hors de Git ; `certeza.py propagar-reglas` les ajoute après les règles génériques dans les fichiers d'instructions globales de vos agents.

---

## Contribuer et sécurité

Voir [CONTRIBUTING.md](../../CONTRIBUTING.md) et [SECURITY.md](../../SECURITY.md). Distribué sous [licence MIT](../../LICENSE).
