#!/usr/bin/env bash
# Sube a GitHub la memoria del proyecto. Lo lanza Claude al acabar cada respuesta. No escribe nada en pantalla.
# Plantilla unica de la skill memoria. Dos casos:
# - memoria/ tiene su propio repositorio: guarda la carpeta entera y una copia de AGENTS.md y CLAUDE.md de la raiz.
# - el proyecto entero es el repositorio: guarda solo memoria/, CLAUDE.md, AGENTS.md y lo que diga EXTRA.
EXTRA=""   # carpetas propias del proyecto que tambien se suben solas, separadas por espacios
MEM="$(cd "$(dirname "$0")" && pwd)" || exit 0
# Privacidad air-gapped: nada sale del ordenador, asi que no se ejecuta nada (ni gh, ni git fetch, ni git push).
# Igual que el motor: un config danado o un valor desconocido valen air-gapped, y CERTEZA_PRIVACIDAD solo endurece.
case "$(printf '%s' "${CERTEZA_PRIVACIDAD:-}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')" in
  ""|privado|equipo) ;;
  *) exit 0 ;;
esac
if [ -f "$MEM/.mem-config.json" ]; then
  MODO=""
  for PY in python3 python py; do
    command -v "$PY" >/dev/null 2>&1 || continue
    MODO="$("$PY" -I -S -c 'import json,sys
try:
    c = json.load(open(sys.argv[1], encoding="utf-8-sig"))
    v = c.get("privacidad") if isinstance(c, dict) else 0
except Exception:
    v = 0
v = v.strip().lower() if isinstance(v, str) else v
print("privado" if v is None or v == "" else v if v in ("privado", "equipo") else "air-gapped")' "$MEM/.mem-config.json" 2>/dev/null)"
    [ -n "$MODO" ] && break
  done
  if [ -z "$MODO" ]; then  # sin Python que responda: se lee a mano y, ante la duda, no se sube nada
    PLANO="$(tr -d '\r\n' < "$MEM/.mem-config.json")"
    MODO=air-gapped
    printf '%s' "$PLANO" | grep -qE '"privacidad"[[:space:]]*:' || MODO=privado
    printf '%s' "$PLANO" | grep -qiE '"privacidad"[[:space:]]*:[[:space:]]*"[[:space:]]*(privado|equipo)[[:space:]]*"' && MODO=privado
  fi
  [ "$MODO" = privado ] || [ "$MODO" = equipo ] || exit 0
fi
if [ -d "$MEM/.git" ]; then
  cd "$MEM" || exit 0
  mkdir -p copia-raiz && for f in AGENTS.md CLAUDE.md; do [ -f "../$f" ] && cp -f "../$f" copia-raiz/; done
  RUTAS="."
  EXCLUIR=":!mem.py :!sincronizar.sh"
else
  cd "$MEM/.." || exit 0
  [ -d .git ] || exit 0
  RUTAS=""
  # Lo que el proyecto excluye en .gitignore se respeta.
  for r in memoria CLAUDE.md AGENTS.md $EXTRA; do [ -e "$r" ] && ! git check-ignore -q "$r" && RUTAS="$RUTAS $r"; done
  EXCLUIR=":!memoria/mem.py :!memoria/sincronizar.sh"
fi
# Sin rutas, `git add -A --` y `git commit --` actuarian sobre TODO el repositorio.
[ -n "$RUTAS" ] || exit 0
# Cerrojo para que no corran dos a la vez. Si se quedo colgado mas de 10 minutos, se quita.
find .git/sincronizando -maxdepth 0 -mmin +10 -exec rmdir {} \; 2>/dev/null
mkdir .git/sincronizando 2>/dev/null || exit 0
trap 'rmdir .git/sincronizando 2>/dev/null' EXIT
[ "$(git branch --show-current)" = main ] || exit 0

# Lo de .mem/ que .gitignore excluye pero entro en git antes (query.log, nube-sync.json...) se saca del
# indice sin borrarlo del disco. Si no, cada consulta lo marca como modificado.
MEMDIR=memoria/.mem; [ "$RUTAS" = "." ] && MEMDIR=.mem
IGNORADOS="$(git ls-files -ci --exclude-standard -- "$MEMDIR" 2>/dev/null)"
[ -n "$IGNORADOS" ] && git rm -q --cached --ignore-unmatch -- $IGNORADOS

if [ -n "$(git status --porcelain -- $RUTAS)" ]; then
  git add -A -- $RUTAS
  # Si parece que va una clave o un token, no se guarda nada. Solo se miran las lineas anadidas
  # (quitar una clave si se puede guardar) y se excluyen solo el motor y este script, que llevan los patrones.
  Q="'"
  # --text y sin bytes nulos: una nota en UTF-16 (lo que escribe `>` en Windows PowerShell 5) git la trata
  # como binaria y su contenido no saldria en el diff.
  # LC_ALL=C en una subshell: con locale UTF-8, tr, grep y sed de macOS cortan o no casan ante bytes que no son
  # UTF-8 valido (la marca FF FE de UTF-16) y la clave pasaria sin verse.
  if (
    export LC_ALL=C
    NUEVAS="$(git diff --cached --text -U0 -- $RUTAS $EXCLUIR | tr -d '\000' | grep -aE '^[+]' | grep -avE '^[+][+][+] ')"
    printf '%s\n' "$NUEVAS" | grep -aqE '(^|[^A-Za-z0-9_-])sk-(ant-)?[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|BEGIN [A-Z ]*PRIVATE KEY|sk_live_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9_-]{20,}|eyJ[A-Za-z0-9_-]+[.]eyJ[A-Za-z0-9_-]+[.]' \
    || printf '%s\n' "$NUEVAS" \
      | grep -aoiE "(password|passwd|contrase(ña|na)|secret|api[_ -]?key|token)[\"$Q]?[[:space:]]*[:=][[:space:]]*[\"$Q]?[^[:space:]\"$Q\`,;()]{12,}" \
      | sed -E "s/^[^:=]*[:=][[:space:]]*[\"$Q]?//" | grep -avE '^[A-Z0-9_]+$' | grep -aE '[0-9]' | grep -aqE '[A-Za-z]'
  ); then
    git reset -q -- $RUTAS
    exit 0
  fi
  # Si todo lo preparado es de RUTAS, se guarda el indice tal cual: asi entra tambien lo que se acaba de sacar
  # de git (`commit -- rutas` lo volveria a meter, porque sigue en disco). Si hay otras cosas preparadas, con las
  # rutas al final el commit lleva solo eso, sin .mem/.
  SOLO=1
  if [ "$RUTAS" != "." ]; then
    for f in $(git diff --cached --name-only); do
      ok=""; for r in $RUTAS; do case "$f" in "$r"|"$r"/*) ok=1;; esac; done
      [ -n "$ok" ] || SOLO=""
    done
  fi
  if [ -n "$SOLO" ]; then
    git commit --quiet --message "memoria: $(date '+%d/%m %H:%M')" || exit 0
  else
    git commit --quiet --message "memoria: $(date '+%d/%m %H:%M')" -- $RUTAS ":!$MEMDIR" || exit 0
  fi
fi

# Sin repositorio en GitHub, se queda en el historial local.
git remote get-url origin >/dev/null 2>&1 || exit 0
# Esto sube TEXTO PLANO. Solo se hace si gh confirma que el repositorio es privado; si es publico,
# no es de GitHub o no se puede comprobar, el commit se queda en local. La copia cifrada es `certeza.py nube`.
# Para otros servidores privados: CERTEZA_GIT_PUSH_SIN_VERIFICAR=1 bajo tu responsabilidad.
if [ "${CERTEZA_GIT_PUSH_SIN_VERIFICAR:-0}" != 1 ]; then
  REPO="$(git remote get-url origin | sed -nE 's#^.*github\.com[:/]([^/]+/[^/]+)$#\1#p' | sed 's/\.git$//')"
  [ -n "$REPO" ] || exit 0
  [ "$(gh repo view "$REPO" --json visibility -q .visibility 2>/dev/null)" = PRIVATE ] || exit 0
fi
git fetch -q origin main || exit 0
if [ -n "$(git log --oneline HEAD..origin/main)" ]; then
  # Sin --autostash: si quedan cambios sin guardar fuera de lo nuestro, no se toca nada y se espera.
  [ -z "$(git status --porcelain --untracked-files=no)" ] || exit 0
  git rebase -q origin/main >/dev/null 2>&1 || { git rebase --abort 2>/dev/null; exit 0; }
fi
[ -n "$(git log --oneline origin/main..HEAD)" ] || exit 0
# Subir solo si todo lo pendiente toca lo de RUTAS. Si hay otros commits sin subir, se espera a que los suba su chat.
if [ "$RUTAS" != "." ]; then
  for f in $(git diff --name-only origin/main HEAD); do
    ok=""; for r in $RUTAS; do case "$f" in "$r"|"$r"/*) ok=1;; esac; done
    [ -n "$ok" ] || exit 0
  done
fi
# Ultimo control antes de subir: `mem.py lint --fast` en verde (sin posibles claves, tamanos dentro del tope).
# Si falla o no hay Python para comprobarlo, no se sube: el commit se queda en local y sale con error 1.
PY=""; for c in python3 python py; do "$c" -c "" >/dev/null 2>&1 && { PY="$c"; break; }; done
RAIZ_PROYECTO="$MEM/.."
LINT="$(cd "$RAIZ_PROYECTO" && [ -n "$PY" ] && "$PY" memoria/mem.py lint --fast 2>&1)" || {
  printf '[certeza] Subida cancelada: lint --fast no pasa (%s).\n%s\n' "${PY:-sin Python}" "$LINT" >&2
  exit 1
}
git push -q origin HEAD:main 2>/dev/null
exit 0
