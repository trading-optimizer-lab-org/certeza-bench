# certeza

[English](../../README.md) · [Español](README.es.md) · [中文](README.zh.md) · [हिन्दी](README.hi.md) · [Português](README.pt.md) · [Français](README.fr.md) · **Deutsch** · [日本語](README.ja.md) · [한국어](README.ko.md) · [Русский](README.ru.md) · [العربية](README.ar.md)

Local-first-Projektgedächtnis für KI-Agenten (Claude Code, Codex, Antigravity und jeden Agenten, der Python ausführen kann).
Es hält das Wissen eines Projekts in einfachen Dateien innerhalb des Projekts fest, beantwortet Fragen mit genau dem Satz, der die Antwort enthält, und **enthält sich, statt zu raten**, wenn das Gedächtnis die Antwort nicht kennt.

- **Einfache Dateien, die du lesen und per Diff vergleichen kannst:** Markdown für Zustand, Lektionen und Notizen, JSONL für Entscheidungen und ein lokaler SQLite-Index, der sich jederzeit neu aufbauen lässt.
- **0 Pflichtabhängigkeiten:** Die Engine ist eine einzige Python-Datei, die nur die Standardbibliothek braucht.
- **0 dauerhaft laufende Server:** Jede Funktion ist ein kurzer Befehl oder ein Agent-Hook.
- **Retrieval mit Enthaltung als Grundsatz:** Wenn keine Textstelle die Wörter verbindet, nach denen du gefragt hast, sagt `ask` genau das.
- **Optionale Ende-zu-Ende-verschlüsselte Cloud-Kopie:** AES-256-GCM, verschlüsselt auf deinem Rechner, gespeichert in einem Tresor, der dir gehört.
- **Technische und nicht-technische Projekte:** Code-Repositories, aber auch Ordner für E-Mail, Vertrieb, Betrieb oder Studium, solange ein KI-Agent damit arbeitet.

> **v1.0.0** (MIT). See [English README](../../README.md) or [Español](README.es.md) for the latest v1.0.0 features (desktop app, team server, OAMF, privacy & AEPD).

---

## Schnellstart (2 Minuten)

Du brauchst Python 3.10+ und Git. Die Engine sucht certeza in `~/certeza` oder in `$CERTEZA_HOME`.

**Linux und macOS**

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

Wenn du an einen anderen Ort klonst, setze `CERTEZA_HOME` auf diesen Ordner. Optional: `python -m pip install -e ".[cloud,docs]"` im geklonten Ordner fügt einen `certeza`-Befehl hinzu, dazu den Cloud-Tresor und die Indizierung von PDF-, Excel- und Word-Dateien.

`montar` legt `memoria/` in deinem Projekt an, ergänzt `AGENTS.md` um einen verwalteten Abschnitt und installiert Hooks, damit der Agent das Gedächtnis beim Start einer Sitzung lädt. Von da an liest und schreibt der Agent das Gedächtnis selbst; du kannst das auch, es sind nur Dateien.

---

## Was gespeichert wird

| Datei | Zweck | Limit |
| --- | --- | --- |
| `memoria/estado.md` | Was gerade läuft und was als Nächstes kommt. Wird neu geschrieben, nicht ergänzt. | 4 KB |
| `memoria/lecciones.md` | Korrekturen des Nutzers, je eine datierte Zeile. | 3 KB |
| `memoria/decisiones.jsonl` | Entscheidungen und was verworfen wurde. Nur Anhängen; `supersede` ersetzt die aktuelle. | keins |
| `memoria/notas/*.md` | Fakten, die es wert sind, behalten zu werden, jeweils mit `confirmada:` (Datum) und `fuente:` (Quelle). | keins |
| `AGENTS.md` + Zustand + Lektionen | Was der Agent beim Start lädt. | 12 KB insgesamt |

Die Suche läuft lokal: SQLite FTS5 mit BM25, allgemeine Sprachsynonyme plus projektspezifische Synonyme und Entscheidungsketten, damit eine ersetzte Entscheidung nie gegen die aktuelle gewinnt. Eine optionale semantische Schicht (`certeza.py instalar-semantico`) ergänzt einen ONNX-Embedder und einen Reranker (`snowflake-arctic-embed-m-v2.0` und `gte-multilingual-reranker-base`, beide Apache-2.0), die einen Text nach dem anderen verarbeiten, ohne Server.

---

## Benchmarks

`evaluar.py` führt den echten `ask`-Ablauf aus: Es nimmt die erste Antwort, ohne auf die erwartete Lösung zu schauen, und bewertet sie. **Antwort** bedeutet, dass das erste Dokument das richtige ist, seine Textstelle den erwarteten Wert enthält und kein überholter Wert durchsickert. **Enthaltung** ist der Anteil der unbeantwortbaren Fragen, bei denen `ask` korrekt nichts zurückgegeben hat.

| Testreihe | Fragen | Antwort | Enthaltung |
| --- | --- | --- | --- |
| Standard (Logistik und Verwaltung, die Domäne, für die das System gebaut wurde) | 38 (32 beantwortbar + 6 unbeantwortbar) | 87.5% | 100% |
| Entwicklungsprüfung (Onlineshop; im Repo, nicht geheim) | 12 (10 + 2) | 100% | 100% |
| Anti-Overfitting (6 neue Domänen, 100 Ablenkungsnotizen) | 60 (48 + 12) | 83.3% | 100% |
| Föderiert (`ask-todos` über 5 synthetische Projekte) | 10 (8 + 2 Fallen) | 100% | 100% |
| Externer Holdout (Sanierung und Tiefbau) | 36 (30 + 6) | 90.0% | 100% |
| **Hart** (`--duro`: 2 große erfundene Projekte, 433 Abschnitte, 48 Entscheidungen) | 103 (77 + 26) | 74.0% | 92.3% |

Reproduzieren mit `python evaluar.py --benchmark --anti-overfit --federado` (immer nur einen Lauf gleichzeitig). Der externe Holdout ist eine private JSON-Datei außerhalb des Repositorys, damit niemand darauf hin optimiert; setze `CERTEZA_EXAMEN_EXTERNO` auf deine eigene Datei, um einen eigenen Test auszuführen. Das Format steht in `python evaluar.py --help`.

**Lies diese Zahlen mit Vorsicht.** Sie stammen aus synthetischen, aufgeräumten Gedächtnissen. Echte Gedächtnisse sind unordentlicher: Notizen verwenden andere Wörter als die Frage, Namen wiederholen sich bei verschiedenen Kunden, und Fakten veralten. In echten Projekten ist die Trefferquote niedriger, und die meisten Fehlgriffe sind umformulierte Fragen, die kein einziges Wort mit der Notiz teilen. Die Designentscheidung lautet **lieber enthalten als erfinden**: Eine falsche Antwort, die selbstsicher vorgetragen wird, kostet mehr als "nicht gefunden, schau stattdessen hier nach".

---

## Design

**Warum `mem.py` eine einzige portable Datei ist.** Jedes Projekt hat in `memoria/mem.py` seine eigene Kopie der Engine. Deshalb läuft sie auf jedem Rechner mit Python ohne Installationsschritt, auch in Cloud-Sandboxes und in CI. Die Masterkopie liegt in diesem Repository, und `python certeza.py propagar` aktualisiert jedes registrierte Projekt. Die Engine wird nie über die Cloud synchronisiert: Nur Daten wandern, der Code kommt immer aus dieser Vorlage.

**Wie die verschlüsselte Cloud funktioniert (`certeza.py nube ...`).** Gepackt werden nur Datendateien (`.md`, `.jsonl`, `.json`, `.txt`, `.csv`) aus `memoria/` und aus den Ordnern, die du angibst. Das Paket wird auf deinem Rechner mit AES-256-GCM verschlüsselt, mit einem zufälligen 32-Byte-Schlüssel, der in `~/.certeza/nube.json` liegt (oder mit einer langen Passphrase, die per scrypt gestreckt wird). Der Header (Projekt, Revision, Eltern, Manifest-Digest) ist authentifiziert, sodass ein Paket aus einem anderen Projekt oder ein manipuliertes Paket abgelehnt wird, bevor sich lokal irgendetwas ändert. Jeder Upload ist eine unveränderliche Revision, die ihre Eltern benennt; laden zwei Rechner gleichzeitig hoch, entstehen sichtbare Zweige, die die nächste Synchronisierung zusammenführt, und abweichende Dateien werden in `memoria/.mem/conflictos/` beiseitegelegt, bis du sie auflöst. Als Backends dienen GitHub Releases in einem **privaten** Repository oder ein S3-kompatibler Bucket wie Cloudflare R2; certeza prüft vor dem Upload, dass der Tresor privat ist, und hält den Upload zurück, wenn es etwas entdeckt, das wie ein Geheimnis aussieht. Geht der Schlüssel verloren, ist die Cloud-Kopie unlesbar, und zwar absichtlich.

**Warum es auch für nicht-technische Projekte funktioniert.** Nichts davon erfordert Code, Tests oder GitHub. Ein Ordner mit Kunden-E-Mails oder Lernnotizen bekommt dieselbe Zustandsdatei, dieselben Lektionen, Entscheidungen und dieselbe Suche. Die Buchführung übernimmt der Agent: Er schreibt den Zustand am Ende einer Aufgabe neu, protokolliert Entscheidungen mit ihren Gründen und fragt das Gedächtnis, bevor er etwas erneut entscheidet.

**Weitere Garantien.**

- Was deinen Rechner verlässt: nichts, außer `instalar-semantico` (lädt Modelle in festen Versionen herunter), `nube` (verschlüsselte Pakete in deinen Tresor), `automejora.py mejorar` (schickt deine Anweisungen an das Modell deiner Wahl und kündigt das vorher an) und dem optionalen Hook `memoria/sincronizar.sh` (Klartext-Push nur in ein GitHub-Repository, das laut `gh` privat ist, und erst nachdem `mem.py lint --fast` bestanden ist).
- Nebenläufigkeit: Dateisperren des Betriebssystems, atomare Schreibvorgänge und ein idempotenter Posteingang für parallele Chats.
- Wiederholte Fehler bekommen eine Sperre statt mehr Text: einen Test, einen Hook oder eine Regel in `.automejora/candados.json`.

---

## Aufbau des Repositorys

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

Persönliche Einstellungen (Sprache, lokale Pfade, Werkzeuge) gehören in `~/.certeza/reglas-personales.md`, außerhalb von Git; `certeza.py propagar-reglas` hängt sie nach den allgemeinen Regeln an die globalen Anweisungsdateien deiner Agenten an.

---

## Mitwirken und Sicherheit

Siehe [CONTRIBUTING.md](../../CONTRIBUTING.md) und [SECURITY.md](../../SECURITY.md). Lizenziert unter der [MIT-Lizenz](../../LICENSE).
