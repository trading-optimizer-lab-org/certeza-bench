"""Comprobador rapido y paralelo de la memoria de los proyectos. Sin IA ni red (0 EUR).

Uso:
  python comprobar.py                    proyectos de proyectos.json (el mismo registro que certeza.py)
  python comprobar.py RUTA [RUTA ...]    carpetas concretas
  python comprobar.py --descubrir        ademas busca ~/*/memoria, ~/Desktop/*/memoria y ~/Documents/*/memoria
  python comprobar.py --sin-check-public no comprueba si un repo publico de GitHub publica memoria/
                                         (por defecto se comprueba con gh en todo proyecto con remoto)
  python comprobar.py --json             salida estructurada
El lint es el completo (incluye notas sin confirmar y lecciones repetidas), no el modo rapido.

Estados por proyecto: correcto | advertencia | fallo | incompleto.
Codigo de salida: 0 todo correcto, 1 hay advertencias, 2 hay fallos o proyectos incompletos (o 0 comprobados).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import registro  # noqa: E402

HOME = Path.home()
EXCLUIR_DESCUBRIR = {"LUNA-fusionado"}


def _run(cmd: list[str], cwd: Path, timeout: int = 60) -> subprocess.CompletedProcess | Exception:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return exc


def git(proyecto: Path, *args: str) -> str:
    if not (proyecto / ".git").exists():
        return ""
    r = _run(["git", "-C", str(proyecto), *args], proyecto, 5)
    return r.stdout.strip() if isinstance(r, subprocess.CompletedProcess) and r.returncode == 0 else ""


def es_publico(proyecto: Path) -> bool | None:
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+)", git(proyecto, "remote", "get-url", "origin"))
    if not m:
        return False
    r = _run(["gh", "repo", "view", m.group(1), "--json", "visibility", "-q", ".visibility"], proyecto, 10)
    if not isinstance(r, subprocess.CompletedProcess) or r.returncode != 0:
        return None
    return r.stdout.strip() == "PUBLIC"


def memoria_publicable(proyecto: Path) -> list[str]:
    """Archivos de datos de memoria/ que git NO ignora (o ya estan versionados)."""
    mem = proyecto / "memoria"
    candidatos = [mem / n for n in ("estado.md", "lecciones.md", "pendientes.md", "decisiones.jsonl")]
    candidatos += sorted((mem / "notas").rglob("*.md")) if (mem / "notas").exists() else []
    rels = [p.relative_to(proyecto).as_posix() for p in candidatos if p.is_file()]
    if not rels:
        return []
    r = _run(["git", "-C", str(proyecto), "check-ignore", *rels], proyecto, 10)
    if not isinstance(r, subprocess.CompletedProcess) or r.returncode not in (0, 1):
        return rels
    ignorados = {l.strip() for l in r.stdout.splitlines()}
    return [x for x in rels if x not in ignorados]


def comprobar_proyecto(proyecto: Path, check_public: bool = True) -> dict:
    out = {"nombre": proyecto.name, "ruta": str(proyecto), "estado": "correcto", "avisos": [], "errores": [], "boot_kb": None}
    mem_py = proyecto / "memoria" / "mem.py"
    if not proyecto.exists():
        return {**out, "estado": "fallo", "errores": ["la carpeta no existe"]}
    if not mem_py.exists():
        return {**out, "estado": "incompleto", "errores": ["falta memoria/mem.py (ejecuta: certeza.py montar o propagar)"]}
    lint = _run([sys.executable, str(mem_py), "lint", "--json"], proyecto)
    if isinstance(lint, Exception):
        out["errores"].append(f"no se pudo ejecutar lint: {lint}")
    elif lint.returncode not in (0, 1):
        out["errores"].append(f"lint fallo (codigo {lint.returncode}): {(lint.stderr or lint.stdout).strip()[-300:]}")
    else:
        try:
            out["avisos"] = list(json.loads(lint.stdout).get("avisos") or [])
        except json.JSONDecodeError:
            out["avisos"] = [l[2:].strip() for l in lint.stdout.splitlines() if l.startswith("- ")]
            if lint.returncode == 1 and not out["avisos"]:
                out["errores"].append(f"lint devolvio 1 sin avisos legibles: {lint.stdout.strip()[-200:]}")
    boot = _run([sys.executable, str(mem_py), "boot"], proyecto)
    if isinstance(boot, Exception) or boot.returncode != 0:
        detalle = boot if isinstance(boot, Exception) else (boot.stderr or boot.stdout).strip()[-300:]
        out["errores"].append(f"boot fallo: {detalle}")
    else:
        try:
            b = json.loads(boot.stdout)
            out["boot_kb"] = b.get("total_kb")
            if b.get("code_drift"):
                out["avisos"].append(f"{len(b['code_drift'])} commit(s) de codigo sin reflejar en estado.md")
        except json.JSONDecodeError:
            out["errores"].append("boot no devolvio JSON valido")
    if check_public and (proyecto / ".git").exists():
        pub = es_publico(proyecto)
        if pub is None:
            out["avisos"].append("no se pudo comprobar la visibilidad del repositorio (gh)")
        elif pub:
            expuestos = memoria_publicable(proyecto)
            if expuestos:
                out["errores"].append(f"PELIGRO: repositorio publico con {len(expuestos)} archivo(s) de memoria/ "
                                      f"sin excluir: {', '.join(expuestos[:5])}")
    out["estado"] = "fallo" if out["errores"] else ("advertencia" if out["avisos"] else "correcto")
    return out


def proyectos_objetivo(args) -> tuple[list[Path], int]:
    """Devuelve (carpetas, numero esperado segun el registro)."""
    if args.carpetas:
        return [Path(a).resolve() for a in args.carpetas], len(args.carpetas)
    registrados = [Path(p["ruta"]).resolve() for p in registro.cargar_proyectos()]
    encontrados = set(registrados)
    if args.descubrir:
        for b in (HOME, HOME / "Desktop", HOME / "Documents"):
            if b.exists():
                encontrados.update(p.parent.resolve() for p in b.glob("*/memoria")
                                   if p.is_dir() and p.parent.name not in EXCLUIR_DESCUBRIR)
    return sorted(encontrados), len(registrados)


def main() -> None:
    t0 = time.perf_counter()
    ap = argparse.ArgumentParser(description="Comprobador rapido de memoria (local, 0 EUR)")
    ap.add_argument("carpetas", nargs="*")
    ap.add_argument("--descubrir", action="store_true", help="Incluye carpetas con memoria/ no registradas")
    ap.add_argument("--sin-check-public", action="store_true",
                    help="No comprueba si un repo publico de GitHub publica memoria/ (se avisa en la salida)")
    ap.add_argument("--check-public", action="store_true", help=argparse.SUPPRESS)  # antiguo: ya es el defecto
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    try:
        proyectos, esperados = proyectos_objetivo(args)
    except registro.RegistroError as exc:
        print(f"[FALLO] {exc}")
        sys.exit(2)
    check_public = not args.sin_check_public
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(proyectos)))) as ex:
        resultados = list(ex.map(lambda p: comprobar_proyecto(p, check_public), proyectos))
    elapsed = time.perf_counter() - t0
    cuenta = {e: sum(1 for r in resultados if r["estado"] == e) for e in ("correcto", "advertencia", "fallo", "incompleto")}
    sin_nada = esperados > 0 and not resultados or (not resultados and not args.carpetas)
    if args.json:
        print(json.dumps({"proyectos": resultados, "resumen": cuenta, "esperados": esperados,
                          "repo_publico_comprobado": check_public, "lint": "completo",
                          "segundos": round(elapsed, 2)}, ensure_ascii=False, indent=2))
    else:
        for r in resultados:
            extra = f" [boot {r['boot_kb']} KB]" if r["boot_kb"] is not None else ""
            print(f"[{r['estado'].upper()}] {r['nombre']}{extra}")
            for e in r["errores"]:
                print(f"  ! {e}")
            for a in r["avisos"]:
                print(f"  - {a}")
        print(f"\nComprobados {len(resultados)} de {esperados} registrados en {elapsed:.2f}s | "
              + ", ".join(f"{k}: {v}" for k, v in cuenta.items()))
        if not check_public:
            print("AVISO: repos publicos SIN COMPROBAR (--sin-check-public): memoria/ podria estar publicada.")
        if sin_nada:
            print("[FALLO] No se comprobo ningun proyecto (revisa proyectos.json).")
    if sin_nada or cuenta["fallo"] or cuenta["incompleto"]:
        sys.exit(2)
    sys.exit(1 if cuenta["advertencia"] else 0)


if __name__ == "__main__":
    main()
