# Contributing

Thanks for helping. certeza is small on purpose, so the bar is: simple, portable, measured.

## Ground rules

- **No mandatory dependencies.** The core (`certeza.py`, `plantilla/mem.py`) must run on the Python
  standard library alone. Optional features import their packages lazily (see `pyproject.toml` extras).
- **No resident servers.** Everything runs as a short command or a hook.
- **Windows, Linux and macOS.** Use `pathlib`, UTF-8 explicitly, and LF line endings in shell scripts.
- **Abstain before inventing.** A retrieval change that answers more questions but lets wrong
  answers through is a regression.
- **No real data.** Tests and benchmarks use fictional names, companies and numbers only.
  `tests/test_higiene_oss.py` guards personal paths and known private names.

## Workflow

```bash
git clone <your-fork-url> ~/certeza
cd ~/certeza
python -m pip install -e ".[dev,cloud,docs]"
python -m pytest -q tests
python evaluar.py --benchmark --anti-overfit --federado
```

1. Make the change in this repository first (`plantilla/mem.py`, hooks, templates).
2. Add or update a test that fails without your change.
3. Run the full test suite and the benchmark. Compare every line of the benchmark with the
   previous run, not only the headline number. Run one `evaluar.py` at a time.
   To keep your machine free, run the heavy batteries on GitHub instead (on demand only, never on push):
   `gh workflow run benchmark.yml -f suite=all` (or `duro`, `classic`). The readable report is in the run
   summary and the JSON in its artifact (`gh run download <run-id>`). It uses only public and fictional data.
4. Keep `plantilla/seccion-memoria.md` small: it is copied into every project's `AGENTS.md`
   and counts against the 12 KB boot budget.
5. Open a pull request describing what changed, why, and the before/after benchmark figures.

The codebase and its messages are mostly in Spanish. Pull requests in English or Spanish are welcome.
