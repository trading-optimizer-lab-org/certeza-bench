"""Expedientes de cliente (F37) e informe AEPD de apoyo (F38), lote L41."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import crear_proyecto
from comandos import expediente

RAIZ = Path(__file__).resolve().parents[1]
NOMBRES_CLIENTE = ("Ana Gómez", "Pedro Ruiz")
URLS_AEPD = (
    "https://www.aepd.es/derechos-y-deberes/cumple-tus-deberes/medidas-de-cumplimiento/actividades-tratamiento",
    "https://www.aepd.es/preguntas-frecuentes/2-tus-obligaciones-como-responsable-del-tratamiento/"
    "7-registro-de-actividades-de-tratamiento/FAQ-0250-como-elaborar-el-rat",
    "https://www.aepd.es/sites/default/files/2020-02/adecuacion-rgpd-ia.pdf",
    "https://www.aepd.es/guias/requisitos-auditorias-tratamientos-incluyan-ia.pdf",
    "https://www.aepd.es/guias/calidad-datos-inteligencia-artificial.pdf",
)
SIN_REGISTRO = "sin registro aún"


def _cli(*args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("LANG", "LC_ALL")}
    env["CERTEZA_LANG"] = "es"
    return subprocess.run([sys.executable, str(RAIZ / "certeza.py"), *args], cwd=RAIZ, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)


def _decisiones(root: Path, registros: list[dict]) -> None:
    (root / "memoria" / "decisiones.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in registros), encoding="utf-8")


def _accesos(root: Path, n: int) -> None:
    carpeta = root / "memoria" / ".mem"
    carpeta.mkdir(exist_ok=True)
    linea = json.dumps({"ts": "2026-12-11T10:00:00Z", "herramienta": "buscar", "cliente": "prueba",
                        "cliente_fiable": False, "resultado": "ok", "huella": "0" * 16, "ms": 1.0})
    (carpeta / "accesos.jsonl").write_text("".join(linea + "\n" for _ in range(n)), encoding="utf-8")


@pytest.mark.parametrize("slug", ["cliente-01", "a", "42", "ana-garcia-2026"])
def test_slug_valido(slug):
    assert expediente.validar_slug(slug)


@pytest.mark.parametrize("slug", ["", "..", "../x", "a/b", "a\\b", "a..b", "Ana", "ana garcia", "a-", "-a",
                                  "ñu", "con", "NUL", "lpt1", "a" * 65])
def test_slug_invalido(slug):
    assert not expediente.validar_slug(slug)


def test_expediente_crear_listar_estado_y_doctor(tmp_path):
    root = crear_proyecto(tmp_path)
    doctor_antes = json.loads(_cli("doctor", str(root), "--json").stdout)

    r = _cli("expediente", "crear", "ana-garcia", "--nombre", "Ana García", "--carpeta", str(root))
    assert r.returncode == 0, r.stderr
    base = root / "memoria" / "notas" / "clientes" / "ana-garcia"
    assert sorted(p.name for p in base.iterdir()) == ["actuaciones.md", "ficha.md", "vencimientos.md"]
    ficha = (base / "ficha.md").read_text(encoding="utf-8")
    assert ficha.startswith("---\nname: Ficha de Ana García\n")
    assert re.search(r"^confirmada: \d{4}-\d{2}-\d{2}$", ficha, re.M)
    assert "fuente: plantilla expediente de certeza" in ficha and "cliente: ana-garcia" in ficha

    indice = (root / "memoria" / "notas" / "MEMORY.md").read_text(encoding="utf-8")
    for archivo in ("ficha.md", "actuaciones.md", "vencimientos.md"):
        assert indice.count(f"(clientes/ana-garcia/{archivo})") == 1

    segundo = _cli("expediente", "crear", "ana-garcia", "--carpeta", str(root))
    assert segundo.returncode == 1
    assert (root / "memoria" / "notas" / "MEMORY.md").read_text(encoding="utf-8") == indice

    listado = json.loads(_cli("expediente", "listar", "--carpeta", str(root), "--json").stdout)
    assert listado["expedientes"] == ["ana-garcia"]

    (base / "actuaciones.md").write_text(
        (base / "actuaciones.md").read_text(encoding="utf-8") + "- 2026-12-02 Primera reunion\n- 2026-12-05 Escrito\n",
        encoding="utf-8")
    (base / "vencimientos.md").write_text(
        "- [ ] 2026-12-20 Presentar recurso\n- [x] 2026-12-01 Cumplido\n- [ ] 2026-12-15 Entregar documentos\n",
        encoding="utf-8")
    estado = json.loads(_cli("expediente", "estado", "ana-garcia", "--carpeta", str(root), "--json").stdout)
    assert estado == {"slug": "ana-garcia", "actuaciones": 2, "vencimientos_abiertos": 2,
                      "proximo_vencimiento": "2026-12-15"}

    doctor_despues = json.loads(_cli("doctor", str(root), "--json").stdout)
    assert doctor_despues["avisos"] == doctor_antes["avisos"]


@pytest.mark.parametrize("slug", ["../x", "..", "a/b", "con", "Ana"])
def test_rechaza_slug_peligroso(tmp_path, slug):
    root = crear_proyecto(tmp_path)
    r = _cli("expediente", "crear", slug, "--carpeta", str(root))
    assert r.returncode == 1
    assert not (root / "memoria" / "notas" / "clientes").exists()
    assert not (tmp_path / "x").exists()


def test_rechaza_nombre_con_corchetes(tmp_path):
    root = crear_proyecto(tmp_path)
    r = _cli("expediente", "crear", "ana", "--nombre", "Ana [x]", "--carpeta", str(root))
    assert r.returncode == 1
    assert not (root / "memoria" / "notas" / "clientes").exists()


def test_sin_memoria_no_crea_nada(tmp_path):
    carpeta = tmp_path / "vacio"
    carpeta.mkdir()
    assert _cli("expediente", "crear", "ana", "--carpeta", str(carpeta)).returncode == 1
    assert not (carpeta / "memoria").exists()


def test_plantillas_con_frontmatter_valido():
    for nombre in ("ficha.md", "actuaciones.md", "vencimientos.md"):
        texto = (RAIZ / "plantilla" / "perfiles" / "expediente" / nombre).read_text(encoding="utf-8")
        cabecera = texto.split("---\n")[1]
        assert "confirmada: {hoy}" in cabecera and "fuente: " in cabecera and "cliente: {slug}" in cabecera


def _informe(root: Path, *extra: str) -> subprocess.CompletedProcess:
    return _cli("informe", "aepd", "--carpeta", str(root), *extra)


def test_informe_cuenta_lo_real_y_cita_la_aepd(tmp_path):
    root = crear_proyecto(tmp_path)
    assert _cli("expediente", "crear", "ana-gomez", "--nombre", NOMBRES_CLIENTE[0], "--carpeta", str(root)).returncode == 0
    assert _cli("expediente", "crear", "pedro-ruiz", "--nombre", NOMBRES_CLIENTE[1], "--carpeta", str(root)).returncode == 0
    _decisiones(root, [
        {"id": "dec-1", "title": "A", "decision": "Usar X", "date": "2026-12-01", "confianza": "verificada"},
        {"id": "dec-2", "title": "B", "decision": "Usar Y", "date": "2026-12-02", "confianza": "cuarentena"},
        {"id": "dec-3", "title": "C", "decision": "Usar Z", "date": "2026-12-03"},
    ])
    _accesos(root, 2)

    r = _informe(root, "--json")
    assert r.returncode == 0, r.stderr
    datos = json.loads(r.stdout)
    hechos = datos["hechos"]
    assert hechos["expedientes"] == 2
    assert hechos["decisiones"] == 3
    assert hechos["cuarentena"] == 1
    assert hechos["accesos"] == 2
    assert hechos["secretos"] == 0
    assert hechos["privacidad"] == SIN_REGISTRO
    assert hechos["cifrado"] == SIN_REGISTRO
    assert hechos["nube"] == SIN_REGISTRO
    assert hechos["certificados"] == SIN_REGISTRO
    assert datos["fuentes"] == list(URLS_AEPD)

    md = _informe(root)
    assert md.returncode == 0, md.stderr
    for url in URLS_AEPD:
        assert url in md.stdout
    assert "Expedientes de cliente: 2" in md.stdout
    assert "Decisiones en cuarentena: 1" in md.stdout
    assert "no es asesoramiento jurídico" in md.stdout.lower()
    for nombre in NOMBRES_CLIENTE:
        assert nombre not in md.stdout and nombre not in r.stdout
    assert "Usar X" not in md.stdout


def test_informe_sin_registro_cuando_faltan_archivos(tmp_path):
    root = crear_proyecto(tmp_path)
    (root / "memoria" / "decisiones.jsonl").unlink()
    hechos = json.loads(_informe(root, "--json").stdout)["hechos"]
    assert hechos["decisiones"] == SIN_REGISTRO
    assert hechos["cuarentena"] == SIN_REGISTRO
    assert hechos["accesos"] == SIN_REGISTRO
    assert hechos["expedientes"] == 0


def test_informe_privacidad_fijada_y_salida_a_archivo(tmp_path):
    root = crear_proyecto(tmp_path)
    cfg = root / "memoria" / ".mem-config.json"
    cfg.write_text(json.dumps({"code_repo": "", "extra_dirs": [], "privacidad": "privado"}), encoding="utf-8")
    destino = tmp_path / "salida" / "informe.md"
    r = _informe(root, "--salida", str(destino))
    assert r.returncode == 0, r.stderr
    texto = destino.read_text(encoding="utf-8")
    assert "Privacidad activa: privado" in texto
    for url in URLS_AEPD:
        assert url in texto


def test_informe_sin_memoria_falla(tmp_path):
    carpeta = tmp_path / "vacio"
    carpeta.mkdir()
    assert _informe(carpeta).returncode == 1


def test_informe_cuenta_los_certificados_de_borrado_reales(tmp_path):
    root = crear_proyecto(tmp_path)
    assert _cli("expediente", "crear", "ana-gomez", "--nombre", NOMBRES_CLIENTE[0], "--carpeta", str(root)).returncode == 0
    assert json.loads(_informe(root, "--json").stdout)["hechos"]["certificados"] == SIN_REGISTRO
    b = _cli("cliente", "borrar", "ana-gomez", "--carpeta", str(root), "--json")
    assert b.returncode == 0, b.stderr
    assert not (root / "memoria" / "notas" / "clientes" / "ana-gomez").exists()
    certs = list((root / "memoria" / ".mem" / "certificados-borrado").glob("borrado-*.json"))
    assert len(certs) == 1
    r = _informe(root, "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["hechos"]["certificados"] == 1
    md = _informe(root).stdout
    assert "Certificados de borrado: 1" in md
    assert NOMBRES_CLIENTE[0] not in md and "ana-gomez" not in md
