# certeza puerta

Puerta Git que compara un cambio con las decisiones vigentes de `memoria/decisiones.jsonl`. No llama a ningún LLM, no usa la red y solo necesita Python y git.

## Estados

- `ok`: nada que decir. No escribe nada.
- `duda` ("no está claro"): un indicio que conviene mirar. **Nunca bloquea.**
- `conflicto`: el cambio incumple una cláusula explícita de una decisión vigente y verificada, en código real y dentro de las rutas de la decisión. Por defecto solo avisa; con `--estricto` bloquea.

## Cómo escribir una decisión que la puerta entienda

En el título o en el texto de la decisión:

- `PROHIBIDO: requests, httpx`: importaciones o dependencias prohibidas (Python, JavaScript, `requirements*.txt`, `pyproject.toml`, `package.json`, `Cargo.toml`, `go.mod`).
- ``PROHIBIDO: `shell=True` ``: texto literal prohibido en el código.

También valen `No usar:`, `Nunca usar:`, `Forbidden:`, `Do not use:` y `Never use:`. Las rutas de la decisión (`--paths` al decidir) limitan dónde aplica. Una cláusula con excepciones (`salvo`, `excepto`, `solo en`...) o con frases, una decisión en cuarentena y las alternativas descartadas solo dan `duda`. La documentación, los comentarios y `memoria/` no cuentan; las pruebas y los textos entre comillas solo dan `duda`.

## pre-commit

```yaml
repos:
  - repo: https://github.com/gomez5757/certeza
    rev: v1.0.0
    hooks:
      - id: certeza-puerta            # avisa
      # - id: certeza-puerta-estricta # bloquea un conflicto inequívoco
```

## GitHub Actions

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
- uses: gomez5757/certeza@v1.0.0
  with:
    estricto: "false"
```

## A mano

```
certeza-puerta                         # lo preparado para el commit
certeza-puerta --rango origin/main...HEAD --json
```
