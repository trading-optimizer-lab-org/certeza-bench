"""Pruebas de `certeza doctor --arreglar` (F07): lista cerrada, simulacion sin escrituras, copia restaurable byte a
byte, idempotencia y comando exacto para cada aviso. HOME y APPDATA van a temporales (conftest + fixture local)."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import certeza
import registro
from comandos import doctor_arreglos as arreglos
from conftest import crear_proyecto, nota

RAIZ = Path(__file__).resolve().parents[1]
PROTEGIDOS_PRUEBA = ("memoria/decisiones.jsonl", "memoria/lecciones.md", "memoria/estado.md", "memoria/notas/dato.md")
HOOK_AJENO = {"type": "command", "command": "echo hook ajeno"}


@pytest.fixture(autouse=True)
def _appdata_aislado(entorno_aislado, monkeypatch):
    monkeypatch.setenv("APPDATA", str(entorno_aislado / "AppData"))
    monkeypatch.setenv("CERTEZA_LANG", "es")


def _roto(base: Path, indice: bool = True, nombre: str = "tienda") -> Path:
    """Proyecto con todos los fallos de la lista cerrada y con archivos protegidos llenos (estado.md pasa el tope)."""
    c = crear_proyecto(base, nombre)
    mem = c / "memoria"
    (mem / "mem.py").write_text("# motor viejo\nimport sys\nsys.exit(0)\n", encoding="utf-8")
    (mem / "decisiones.jsonl").write_text('{"id": "dec-1", "texto": "usar sqlite"}\n', encoding="utf-8")
    (mem / "lecciones.md").write_text("# Lecciones\n- 2026-12-01: probar antes de cerrar.\n", encoding="utf-8")
    (mem / "estado.md").write_text("# Estado\n" + "x" * 5000 + "\n", encoding="utf-8")
    nota(c, "dato.md", "# Dato\nEl puerto es 8080.")
    (mem / "notas" / "MEMORY.md").unlink()
    (mem / ".gitignore").write_text("propio.txt\n", encoding="utf-8")
    settings = c / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"otra": 1, "hooks": {
        "SessionStart": [{"hooks": [{"type": "command", "command": "python memoria/mem.py session-start"}]}],
        "PostToolUse": [{"matcher": "*", "hooks": [HOOK_AJENO]}]}}, indent=2), encoding="utf-8")
    if indice:
        (mem / ".mem").mkdir(exist_ok=True)
        (mem / ".mem" / "index.sqlite").write_bytes(b"esto no es una base de datos sqlite " * 20)
    return c


def _hashes(c: Path, rels) -> dict:
    return {r: hashlib.sha256((c / r).read_bytes()).hexdigest() for r in rels}


def _arbol(c: Path, excluir: tuple[str, ...] = ("memoria/.mem/backups",)) -> dict:
    out = {}
    for p in sorted(c.rglob("*")):
        rel = p.relative_to(c).as_posix()
        if any(rel == e or rel.startswith(e + "/") for e in excluir):
            continue
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "<carpeta>"
    return out


def _arbol_de(arbol: dict, sin: str) -> dict:
    return {k: v for k, v in arbol.items() if k != sin and not k.startswith(sin + "/")}


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(RAIZ / "certeza.py"), *args], cwd=RAIZ, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=300)


def _arreglar_json(c: Path, *extra: str) -> dict:
    r = _cli("doctor", str(c), "--arreglar", "--json", *extra)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


def _lineas(p: Path) -> list[str]:
    return p.read_text(encoding="utf-8").splitlines()


# ---------------------------------------------------------------------
# Lista cerrada
# ---------------------------------------------------------------------
def test_la_lista_cerrada_no_incluye_archivos_protegidos(tmp_path):
    assert not arreglos.GESTIONADOS & arreglos.PROTEGIDOS
    notas = [r for r in arreglos.GESTIONADOS if r.startswith("memoria/notas/")]
    assert notas == [arreglos.MEMORY_MD], "de las notas solo puede crear MEMORY.md"
    plan = arreglos.planificar(_roto(tmp_path))
    assert [a["id"] for a in plan["arreglos"]] == list(arreglos.ARREGLOS), "detecta los 7 casos de la lista"
    for a in plan["arreglos"]:
        assert set(a["archivos"]) <= arreglos.GESTIONADOS, a


def test_arregla_los_casos_seguros_y_nunca_toca_los_protegidos(tmp_path):
    c = _roto(tmp_path)
    antes = _hashes(c, PROTEGIDOS_PRUEBA)

    res = _arreglar_json(c)

    assert res["error"] is None and res["modo"] == "arreglar"
    assert [a["id"] for a in res["arreglos"]] == list(arreglos.ARREGLOS)
    assert _hashes(c, PROTEGIDOS_PRUEBA) == antes, "decisiones, lecciones, estado y notas siguen igual"
    mem = c / "memoria"
    assert (mem / "mem.py").read_bytes() == (RAIZ / "plantilla" / "mem_lanzador.py").read_bytes()
    assert (mem / "_mem_motor.py").read_bytes() == (RAIZ / "plantilla" / "mem.py").read_bytes()
    gi = _lineas(mem / ".gitignore")
    assert gi[0] == "propio.txt" and all(x in gi for x in certeza.GITIGNORE_REQUERIDO)
    assert _lineas(mem / ".gitattributes") == certeza.GITATTRIBUTES_REQUERIDO
    settings = json.loads((c / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert settings["otra"] == 1
    assert HOOK_AJENO in [h for b in settings["hooks"]["PostToolUse"] for h in b["hooks"]], "conserva hooks ajenos"
    assert certeza.fusionar_hooks_claude(c, dry_run=True) == []
    assert certeza.fusionar_hooks_antigravity(c, dry_run=True) == []
    assert (mem / "notas" / "MEMORY.md").is_file()
    con = sqlite3.connect(str(mem / ".mem" / "index.sqlite"))
    try:
        assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        con.close()
    # estado.md pasa el tope: se informa con su comando, no se recorta.
    tope = [m for m in res["manuales"] if m["id"] == "tope"]
    assert tope and "memoria/estado.md" in tope[0]["aviso"]
    assert 'mem.py" lint' in tope[0]["comando"]
    copia = Path(res["copia"])
    assert copia.parent == mem / ".mem" / "backups" and (copia / "manifiesto.json").is_file()
    assert res["restaurar"] == arreglos.cmd_restaurar(c.resolve(), copia)
    assert arreglos.planificar(c)["arreglos"] == []


def test_memory_md_existente_nunca_se_reescribe(tmp_path):
    c = crear_proyecto(tmp_path)
    antes = _hashes(c, ("memoria/notas/MEMORY.md",))
    plan = arreglos.arreglar_proyecto(c)
    assert "memory_md" not in [a["id"] for a in plan["arreglos"]]
    assert _hashes(c, ("memoria/notas/MEMORY.md",)) == antes


# ---------------------------------------------------------------------
# Simulacion
# ---------------------------------------------------------------------
@pytest.mark.parametrize("flags", [("--simular",), ("--dry-run",), ("--arreglar", "--simular"), ("--fix", "--dry-run")])
def test_simular_no_escribe_nada_en_disco(tmp_path, flags):
    c = _roto(tmp_path)
    antes = _arbol(c, excluir=())

    r = _cli("doctor", str(c), *flags)

    assert r.returncode == 0, r.stdout + r.stderr
    assert "[SIMULACION]" in r.stdout and "7 arreglo(s)" in r.stdout
    assert _arbol(c, excluir=()) == antes, "ni un archivo ni una carpeta nuevos o cambiados"
    assert not (c / "memoria" / ".mem" / "backups").exists()


def test_simular_en_json_describe_el_plan_sin_copia(tmp_path):
    c = _roto(tmp_path, indice=False)
    antes = _arbol(c, excluir=())
    r = _cli("doctor", str(c), "--simular", "--json")
    res = json.loads(r.stdout)
    assert res["modo"] == "simular" and res["copia"] is None and len(res["arreglos"]) == 6
    assert all(a["problema"] and a["accion"] and a["archivos"] for a in res["arreglos"])
    assert _arbol(c, excluir=()) == antes


# ---------------------------------------------------------------------
# Copia y restauracion
# ---------------------------------------------------------------------
def test_restaurar_por_nombre_deja_el_arbol_exacto(tmp_path):
    c = _roto(tmp_path, indice=False)
    antes = _arbol(c)

    res = _arreglar_json(c)
    assert _arbol(c) != antes
    r = _cli("doctor", str(c), "--restaurar", Path(res["copia"]).name)

    assert r.returncode == 0, r.stdout + r.stderr
    assert "[RESTAURADO]" in r.stdout
    # Solo queda memoria/.mem/, que guarda la propia copia.
    assert _arbol(c, excluir=("memoria/.mem",)) == _arbol_de(antes, "memoria/.mem"), "mismos bytes, nada nuevo"


def test_restaurar_indice_danado_devuelve_los_mismos_bytes(tmp_path):
    c = _roto(tmp_path)
    idx = c / arreglos.INDICE
    original = idx.read_bytes()
    protegidos = _hashes(c, PROTEGIDOS_PRUEBA)

    res = _arreglar_json(c)
    assert not arreglos.indice_danado(c)
    r = _cli("doctor", str(c), "--restaurar", res["copia"], "--json")

    assert r.returncode == 0, r.stdout + r.stderr
    assert idx.read_bytes() == original
    assert not (c / (arreglos.INDICE + "-wal")).exists() and not (c / (arreglos.INDICE + "-shm")).exists()
    assert (c / "memoria" / "mem.py").read_text(encoding="utf-8").startswith("# motor viejo")
    assert _hashes(c, PROTEGIDOS_PRUEBA) == protegidos


def test_un_fallo_a_mitad_restaura_todo_solo(tmp_path, monkeypatch):
    c = _roto(tmp_path, indice=False)
    antes = _arbol(c)

    def falla(_carpeta):
        raise RuntimeError("disco lleno simulado")

    monkeypatch.setattr(arreglos, "_arreglar_memory_md", falla)
    plan = arreglos.arreglar_proyecto(c)

    assert "disco lleno simulado" in plan["error"] and plan["restaurar"] is None
    assert _arbol(c, excluir=("memoria/.mem",)) == _arbol_de(antes, "memoria/.mem"), "los arreglos hechos se deshacen"


@pytest.mark.parametrize("ruta", ["memoria/decisiones.jsonl", "../fuera.txt", "memoria/notas/dato.md"])
def test_restaurar_rechaza_rutas_fuera_de_la_lista_cerrada(tmp_path, ruta):
    c = _roto(tmp_path, indice=False)
    copia = Path(_arreglar_json(c)["copia"])
    man_p = copia / "manifiesto.json"
    man = json.loads(man_p.read_text(encoding="utf-8"))
    man["archivos"].append({"ruta": ruta, "existia": False})
    man_p.write_text(json.dumps(man), encoding="utf-8")
    despues = _arbol(c)

    r = _cli("doctor", str(c), "--restaurar", str(copia))

    assert r.returncode == 2 and "lista cerrada" in r.stdout
    assert _arbol(c) == despues, "no toca nada si el manifiesto no es valido"


def test_restaurar_rechaza_una_copia_alterada(tmp_path):
    c = _roto(tmp_path, indice=False)
    copia = Path(_arreglar_json(c)["copia"])
    (copia / "archivos" / "memoria" / "mem.py").write_text("alterado\n", encoding="utf-8")
    despues = _arbol(c)

    r = _cli("doctor", str(c), "--restaurar", str(copia))

    assert r.returncode == 2 and "alterada" in r.stdout
    assert _arbol(c) == despues


# ---------------------------------------------------------------------
# Idempotencia
# ---------------------------------------------------------------------
def test_segunda_pasada_no_cambia_nada_ni_crea_otra_copia(tmp_path):
    c = _roto(tmp_path)
    primera = _arreglar_json(c)
    assert primera["copia"]
    tras_primera = _arbol(c, excluir=())

    segunda = _arreglar_json(c)
    r = _cli("doctor", str(c), "--arreglar")

    assert segunda["arreglos"] == [] and segunda["copia"] is None
    assert "nada que arreglar" in r.stdout
    assert _arbol(c, excluir=()) == tras_primera
    assert len(list((c / "memoria" / ".mem" / "backups").iterdir())) == 1


def test_arreglar_todos_recorre_los_proyectos_registrados(tmp_path):
    a = _roto(tmp_path, indice=False, nombre="uno")
    b = crear_proyecto(tmp_path, "dos")
    registro.registrar(a)
    registro.registrar(b)

    r = _cli("doctor", "--todos", "--arreglar", "--json")

    assert r.returncode == 0, r.stdout + r.stderr
    planes = {Path(p["ruta"]).name: p for p in json.loads(r.stdout)}
    assert len(planes["uno"]["arreglos"]) == 6 and planes["uno"]["copia"]
    assert arreglos.planificar(a)["arreglos"] == [] and arreglos.planificar(b)["arreglos"] == []


# ---------------------------------------------------------------------
# Comando exacto por aviso
# ---------------------------------------------------------------------
COMANDO = re.compile(r'(^|: )(certeza|python) ')


def test_cada_aviso_de_doctor_lleva_su_comando_exacto(tmp_path):
    c = _roto(tmp_path)
    res = certeza.diagnosticar_proyecto(c)

    assert len(res["avisos"]) >= 8 and len(res["comandos"]) == len(res["avisos"])
    for aviso, cmd in zip(res["avisos"], res["comandos"]):
        assert COMANDO.search(cmd), (aviso, cmd)
    por_aviso = dict(zip(res["avisos"], res["comandos"]))
    arreglar = arreglos.cmd_arreglar(c.resolve())
    assert por_aviso["memoria/mem.py desactualizado respecto a la plantilla (usa: certeza propagar)"] == arreglar
    assert por_aviso["Falta memoria/notas/MEMORY.md"] == arreglar
    assert por_aviso["Indice de busqueda danado (memoria/.mem/index.sqlite)"] == arreglar
    tope = next(v for k, v in por_aviso.items() if k.startswith("memoria/estado.md pasa el tope"))
    assert tope.endswith(arreglos.cmd_lint(c.resolve()))

    r = _cli("doctor", str(c))
    lineas = r.stdout.splitlines()
    marcas = [i for i, linea in enumerate(lineas) if linea.startswith("  [!] ")]
    assert len(marcas) == len(res["avisos"])
    assert all(lineas[i + 1].startswith("      arreglo: ") for i in marcas)


def test_avisos_sin_memoria_o_sin_carpeta_tambien_llevan_comando(tmp_path):
    sin_mem = tmp_path / "vacio"
    sin_mem.mkdir()
    res = certeza.diagnosticar_proyecto(sin_mem)
    assert res["comandos"] == [arreglos.cmd_montar(sin_mem.resolve())]
    res = certeza.diagnosticar_proyecto(tmp_path / "no-existe")
    assert len(res["comandos"]) == len(res["avisos"]) == 1 and COMANDO.search(res["comandos"][0])

    c = crear_proyecto(tmp_path)
    (c / "memoria" / "estado.md").unlink()
    plan = arreglos.planificar(c)
    assert {"id": "montar", "aviso": "Falta memoria/estado.md", "comando": arreglos.cmd_montar(c.resolve())} \
        in plan["manuales"]
    assert not (c / "memoria" / "estado.md").exists(), "estado.md no se crea solo"


def test_p1_ctrl_c_a_mitad_tambien_restaura_y_se_propaga(tmp_path, monkeypatch):
    """Un Ctrl+C entre arreglos no deja el proyecto a medias (p. ej. mem.py y _mem_motor.py de versiones
    distintas): se restaura la copia y la interrupcion sigue su curso."""
    c = _roto(tmp_path, indice=False)
    antes = _arbol(c)

    def interrumpe(_carpeta):
        raise KeyboardInterrupt

    monkeypatch.setattr(arreglos, "_arreglar_memory_md", interrumpe)
    with pytest.raises(KeyboardInterrupt):
        arreglos.arreglar_proyecto(c)
    assert _arbol(c, excluir=("memoria/.mem",)) == _arbol_de(antes, "memoria/.mem"), "los arreglos hechos se deshacen"


def _enlazar_carpeta(enlace: Path, destino: Path) -> None:
    """Enlace simbolico o, en Windows sin permiso, union de carpetas (mklink /J no lo pide)."""
    import os

    try:
        os.symlink(destino, enlace, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            pytest.skip("no se pueden crear enlaces")
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(enlace), str(destino)], capture_output=True)
        if r.returncode != 0:
            pytest.skip("no se pueden crear uniones")


def test_p1_enlace_que_sale_del_proyecto_no_se_escribe(tmp_path):
    c = _roto(tmp_path, indice=False)
    import shutil

    externo = tmp_path / "global-claude"
    externo.mkdir()
    ajeno = json.dumps({"hooks": {}}, indent=2)
    (externo / "settings.json").write_text(ajeno, encoding="utf-8")
    shutil.rmtree(c / ".claude")
    _enlazar_carpeta(c / ".claude", externo)
    plan = arreglos.arreglar_proyecto(c)
    assert plan["error"] is None
    assert "hooks_claude" not in [a["id"] for a in plan["arreglos"]]
    assert any(m["id"] == "enlace" for m in plan["manuales"])
    assert (externo / "settings.json").read_text(encoding="utf-8") == ajeno


def test_p1_restaurar_no_pisa_lo_escrito_despues(tmp_path):
    c = _roto(tmp_path, indice=False)
    plan = arreglos.arreglar_proyecto(c)
    indice = c / arreglos.MEMORY_MD
    indice.write_text("# Indice\n- [Dato](dato.md)\n", encoding="utf-8")
    with pytest.raises(arreglos.ArregloError, match="MEMORY.md"):
        arreglos.restaurar(Path(plan["copia"]))
    assert indice.read_text(encoding="utf-8").endswith("(dato.md)\n")


def test_p1_arreglar_sin_carpeta_ni_todos_no_toca_nada(tmp_path):
    a = _roto(tmp_path, indice=False, nombre="uno")
    registro.registrar(a)
    antes = _arbol(a)
    r = _cli("doctor", "--arreglar")
    assert r.returncode == 2 and "--todos" in r.stdout
    assert _arbol(a) == antes


def test_p1_gitignore_que_es_carpeta_da_aviso_y_no_traceback(tmp_path):
    c = crear_proyecto(tmp_path, "rara")
    gi = c / "memoria" / ".gitignore"
    if gi.exists():
        gi.unlink()
    gi.mkdir()
    plan = arreglos.planificar(c)
    assert "gitignore" not in [a["id"] for a in plan["arreglos"]]
    assert any(m["id"] in ("lectura", "codificacion") for m in plan["manuales"])
