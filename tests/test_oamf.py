"""OAMF v0 (L61): esquema, validador, exportar, importar sin perdida, seguridad y suite de conformidad."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import certeza  # noqa: E402
from comandos import exportar  # noqa: E402
from formato import validar as v  # noqa: E402
from formato.conformidad.ejecutar import ejecutar_conformidad  # noqa: E402
from formato.importar import importar_paquete  # noqa: E402

CONF = RAIZ / "formato" / "conformidad"
CASOS = json.loads((CONF / "casos.json").read_text(encoding="utf-8"))
CLAVE_FALSA = "ghp_" + "a1B2" * 9

NOTA_OBSIDIAN = ("---\nconfirmada: 2026-12-10\nfuente: reunion de equipo\nautor: ana\nagente: \ncapa: equipo\n"
                 "tags:\n  - base-de-datos\n  - \"[[sqlite]]\"\ndescripcion: >\n  texto en\n  bloque\n---\n"
                 "# SQLite\n\nCuerpo literal con `codigo`, tildes (camión) y U+2028:\u2028fin.\n\n- [ ] tarea\n")
NOTA_CRLF_BOM = "\ufeff---\r\nconfianza: verificada\r\nfuente: correo\r\n---\r\nNota con CRLF y BOM.\r\n"
NOTA_CUARENTENA = ("---\nconfianza: cuarentena\nautor: importador\nagente: codex\nconfirmada: 2026-12-09\n"
                   "fuente: codex\nfuente_sha: abc123\n---\nTraida de otra herramienta.\n")


def _motor():
    return certeza.motor()


def _memoria_completa(root: Path) -> dict:
    """Memoria con todo lo que OAMF debe conservar. Devuelve las ids por papel."""
    m = _motor()
    mem = root / "memoria"
    (mem / "notas" / "importados").mkdir(parents=True)
    (mem / "estado.md").write_bytes("# estado\r\n\r\nSiguiente: medir (2026-12-11).\r\n".encode("utf-8"))
    (mem / "lecciones.md").write_text("# lecciones\n- 2026-12-08: una leccion.\n", encoding="utf-8", newline="")
    (mem / "pendientes.md").write_text("- revisar\n", encoding="utf-8", newline="")
    (mem / ".mem-config.json").write_text(json.dumps({"privacidad": "privado", "confianza_agente": "cuarentena",
                                                      "code_repo": "../codigo", "nube": False}), encoding="utf-8")
    kw = {"git": False, "reindex": False}
    a = m.add_decision(root, "Base de datos", "Usar SQLite", "Postgres", "Sin servidor", paths=["motor/x.py"],
                       procedencia={"autor": "ana", "canal": "consola"}, **kw)
    b = m.add_decision(root, "Base de datos", "SQLite con WAL", "", "Concurrencia\u2028real", supersedes=a["id"],
                       responde_a="que base usamos", **kw)
    c = m.add_decision(root, "Idioma", "Espanol", confianza="cuarentena",
                       procedencia={"agente": "bot", "modelo": "m1", "canal": "mcp"}, **kw)
    m.procedencia_confirmar_decision(root, c["id"], autor="ana", reindex=False)
    d = m.add_decision(root, "Prueba", "Borrar luego", **kw)
    m.anular_decisiones(root, [d["id"]], "error", reindex=False)
    q = m.add_decision(root, "Pendiente de revisar", "Quiza", confianza="cuarentena",
                       procedencia={"agente": "bot", "canal": "mcp"}, **kw)
    (mem / "notas" / "sqlite.md").write_text(NOTA_OBSIDIAN, encoding="utf-8", newline="")
    (mem / "notas" / "correo.md").write_bytes(NOTA_CRLF_BOM.encode("utf-8"))
    (mem / "notas" / "importados" / "codex-x-abc123.md").write_text(NOTA_CUARENTENA, encoding="utf-8", newline="")
    (mem / "notas" / "MEMORY.md").write_text("- [SQLite](sqlite.md)\n", encoding="utf-8", newline="")
    (mem / "notas" / "imagen.png").write_bytes(b"\x89PNG")
    return {"a": a["id"], "b": b["id"], "c": c["id"], "d": d["id"], "q": q["id"]}


def _archivos(mem: Path) -> dict[str, bytes]:
    nombres = ["estado.md", "lecciones.md", "pendientes.md", "decisiones.jsonl"]
    out = {n: (mem / n).read_bytes() for n in nombres if (mem / n).exists()}
    for p in sorted((mem / "notas").rglob("*.md")):
        out["notas/" + p.relative_to(mem / "notas").as_posix()] = p.read_bytes()
    return out


# ---------------------------------------------------------------------------------------------------------------
# Ida y vuelta
# ---------------------------------------------------------------------------------------------------------------

def test_ida_y_vuelta_sin_perdida_de_ningun_campo_ni_byte(tmp_path):
    origen = tmp_path / "proy"
    ids = _memoria_completa(origen)
    salida = tmp_path / "proy.oamf.json"
    res = exportar.exportar(origen, salida, incluir_cuarentena=True)
    assert res["omitidos"] == ["notas/imagen.png"]
    assert v.validar_archivo(salida) == []

    # Ida y vuelta de una exportacion propia: solo con conservar_verificacion (por defecto todo entra en cuarentena).
    importar_paquete(salida, tmp_path / "copia", conservar_verificacion=True)
    mem_a, mem_b = origen / "memoria", tmp_path / "copia" / "memoria"
    assert _archivos(mem_b) == _archivos(mem_a)  # bytes identicos: BOM, CRLF, U+2028, encabezados y cuerpos

    m = _motor()
    raw_a, raw_b = m.read_decisions_raw(origen)[0], m.read_decisions_raw(tmp_path / "copia")[0]
    assert raw_a == raw_b
    vig = {r["id"]: r for r in m.load_decisions(tmp_path / "copia")}
    assert vig[ids["a"]]["status"] == "overturned" and vig[ids["a"]]["superseded_by"] == ids["b"]
    assert vig[ids["b"]]["responde_a"] == "que base usamos"
    assert vig[ids["a"]]["procedencia"] == {"autor": "ana", "agente": "", "modelo": "", "canal": "consola"}
    assert vig[ids["c"]]["confianza"] == "verificada" and vig[ids["c"]]["confirmacion"]["por"] == "ana"
    assert vig[ids["d"]]["status"] == "overturned" and vig[ids["d"]]["anulada"] == "error"
    assert vig[ids["q"]]["confianza"] == "cuarentena"
    cfg = json.loads((mem_b / ".mem-config.json").read_text(encoding="utf-8"))
    assert cfg == {"privacidad": "privado", "confianza_agente": "cuarentena"}  # sin rutas ni nube

    paquete = json.loads(salida.read_text(encoding="utf-8"))
    notas = {n["ruta"]: n for n in paquete["artefactos"]["notas"]}
    assert notas["sqlite.md"]["propiedades"]["tags"] == ["base-de-datos", "[[sqlite]]"]
    assert notas["sqlite.md"]["propiedades"]["descripcion"] == "texto en bloque"
    assert notas["importados/codex-x-abc123.md"]["confianza"] == "cuarentena"
    assert paquete["filtros"] == {"cuarentena": "incluida", "secretos": "ninguno"}
    assert str(tmp_path) not in salida.read_text(encoding="utf-8")  # sin rutas absolutas


def test_lineas_no_canonicas_corruptas_y_campos_desconocidos_sobreviven(tmp_path):
    mem = tmp_path / "proy" / "memoria"
    mem.mkdir(parents=True)
    texto = ('\ufeff{"title": "T", "id": "dec-1", "decision": "D", "x_ext": {"a": [1, 2.5, null]}}\r\n\r\n'
             'esto no es json\r\n{"id":"dec-2","title":"U","decision":"E","supersedes":"dec-1"}\r\n')
    (mem / "decisiones.jsonl").write_bytes(texto.encode("utf-8"))
    paquete, informe = exportar.construir_paquete(tmp_path / "proy", incluir_cuarentena=True)
    dec = paquete["artefactos"]["decisiones"]
    assert dec["texto_original"] == texto and informe["lineas_no_validas"] == [3]
    assert dec["registros"][0]["x_ext"] == {"a": [1, 2.5, None]}
    importar_paquete(paquete, tmp_path / "copia", conservar_verificacion=True)
    assert (tmp_path / "copia" / "memoria" / "decisiones.jsonl").read_bytes() == texto.encode("utf-8")


def test_registros_canonicos_no_duplican_el_texto(tmp_path):
    ids = _memoria_completa(tmp_path / "proy")
    paquete, _ = exportar.construir_paquete(tmp_path / "proy", incluir_cuarentena=True)
    dec = paquete["artefactos"]["decisiones"]
    assert "texto_original" not in dec
    assert ids["q"] in {r["id"] for r in dec["registros"]}


def test_cuarentena_fuera_por_defecto_y_sustituidas_retenidas(tmp_path):
    root = tmp_path / "proy"
    ids = _memoria_completa(root)
    m = _motor()
    # Una decision en cuarentena sustituida por una verificada se conserva: sin ella supersedes quedaria colgando.
    s = m.add_decision(root, "Hora", "09:00", confianza="cuarentena", git=False, reindex=False)
    m.add_decision(root, "Hora", "10:00", supersedes=s["id"], git=False, reindex=False)
    paquete, informe = exportar.construir_paquete(root)
    ids_exp = {r["id"] for r in paquete["artefactos"]["decisiones"]["registros"]}
    assert ids["q"] not in ids_exp and ids["c"] in ids_exp and s["id"] in ids_exp
    assert informe["decisiones_fuera"] == 1 and informe["retenidas"] == [s["id"]]
    assert informe["notas_fuera"] == 1
    assert "importados/codex-x-abc123.md" not in {n["ruta"] for n in paquete["artefactos"]["notas"]}
    assert paquete["filtros"]["cuarentena"] == "excluida"
    assert v.validar(paquete) == []


# ---------------------------------------------------------------------------------------------------------------
# Conformidad y esquema
# ---------------------------------------------------------------------------------------------------------------

def test_suite_de_conformidad_completa_en_verde():
    res = ejecutar_conformidad()
    assert res["ok"], res["fallos"]
    assert res["total"] >= 30


@pytest.mark.parametrize("nombre", CASOS["validos"])
def test_casos_validos_se_aceptan(nombre):
    assert v.validar_archivo(CONF / "validos" / nombre) == []


@pytest.mark.parametrize("nombre,codigo", sorted(CASOS["invalidos"].items()))
def test_casos_invalidos_se_rechazan_con_su_motivo(nombre, codigo):
    errores = v.validar_archivo(CONF / "invalidos" / nombre)
    assert codigo in {e["codigo"] for e in errores}
    assert all(e["ruta"].startswith("$") and e["mensaje"] for e in errores)


def test_casos_obligatorios_de_la_suite_estan():
    codigos = set(CASOS["invalidos"].values())
    for c in ("falta_campo", "version_incompatible", "ruta_peligrosa", "fecha_invalida", "ciclo_supersedes",
              "supersedes_inexistente", "confianza_desconocida", "huella"):
        assert c in codigos


def test_esquema_valido_y_coherente_con_el_validador():
    esquema = json.loads(v.ESQUEMA.read_text(encoding="utf-8"))
    assert esquema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert esquema["properties"]["oamf_version"]["const"] == v.OAMF_VERSION
    reg = esquema["$defs"]["registroDecision"]["properties"]
    assert tuple(reg["confianza"]["enum"]) == v.CONFIANZAS
    assert tuple(reg["status"]["enum"]) == v.ESTADOS
    assert tuple(esquema["$defs"]["procedencia"]["properties"]["canal"]["enum"][1:]) == v.CANALES
    assert tuple(esquema["properties"]["proyecto"]["properties"]["configuracion"]["properties"]) == \
        v.CLAVES_CONFIGURACION
    assert esquema["x-oamf-alias"]["tema"] == "title" and esquema["x-oamf-alias"]["motivo"] == "why"


def test_lorekit_y_w3c_citados_en_esquema_y_conformidad():
    for ruta in (v.ESQUEMA, CONF / "README.md"):
        texto = ruta.read_text(encoding="utf-8")
        assert "LoreKit" in texto and "lorekit.io" in texto
        assert "W3C" in texto and "w3.org/community/ai-agent-memory-interop" in texto


def test_paquete_exportado_validado_y_alterado_se_rechaza(tmp_path):
    _memoria_completa(tmp_path / "proy")
    paquete, _ = exportar.construir_paquete(tmp_path / "proy", incluir_cuarentena=True)
    malo = copy.deepcopy(paquete)
    malo["artefactos"]["notas"][0]["contenido"] += "x"
    assert "huella" in {e["codigo"] for e in v.validar(malo)}


# ---------------------------------------------------------------------------------------------------------------
# Seguridad
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("ruta", ["../fuera.md", "a/../../fuera.md", "/etc/x.md", "C:/x.md", "c:x.md", "a\\b.md",
                                  "NUL.md", "aux.txt.md", "a//b.md", "./a.md", "nota.md ", "x.py", "a\x00.md"])
def test_rutas_peligrosas(ruta):
    assert v.problema_ruta(ruta)


def test_importar_rechaza_traversal_y_no_escribe_nada(tmp_path):
    _memoria_completa(tmp_path / "proy")
    paquete, _ = exportar.construir_paquete(tmp_path / "proy", incluir_cuarentena=True)
    paquete["artefactos"]["notas"][0]["ruta"] = "../../fuera.md"
    with pytest.raises(v.OamfError, match="ruta_peligrosa"):
        importar_paquete(paquete, tmp_path / "dest")
    assert not (tmp_path / "dest").exists() and not (tmp_path / "fuera.md").exists()


def test_importar_no_sobrescribe_una_memoria_con_contenido(tmp_path):
    _memoria_completa(tmp_path / "proy")
    paquete, _ = exportar.construir_paquete(tmp_path / "proy")
    (tmp_path / "dest" / "memoria").mkdir(parents=True)
    (tmp_path / "dest" / "memoria" / "estado.md").write_text("mio", encoding="utf-8")
    with pytest.raises(v.OamfError, match="vacia"):
        importar_paquete(paquete, tmp_path / "dest")
    assert (tmp_path / "dest" / "memoria" / "estado.md").read_text(encoding="utf-8") == "mio"
    assert [p.name for p in (tmp_path / "dest").iterdir()] == ["memoria"]  # sin restos temporales


def test_secretos_bloquean_por_defecto_sin_mostrar_el_valor(tmp_path):
    root = tmp_path / "proy"
    _memoria_completa(root)
    with open(root / "memoria" / "notas" / "sqlite.md", "a", encoding="utf-8", newline="") as f:
        f.write(f"token del repo: {CLAVE_FALSA}\n")
    _motor().add_decision(root, "Acceso", "Usar api_key=Xy12345678abcdef en pruebas", git=False, reindex=False)
    with pytest.raises(exportar.SecretosEncontrados) as exc:
        exportar.exportar(root, tmp_path / "s.oamf.json")
    lugares = exc.value.lugares
    assert any(x.startswith("notas/sqlite.md:") for x in lugares)
    assert any(x.startswith("decisiones.jsonl:") for x in lugares)
    assert CLAVE_FALSA not in str(exc.value) + " ".join(lugares)
    assert not (tmp_path / "s.oamf.json").exists()


def test_sin_secretos_redacta_y_el_paquete_sigue_valido(tmp_path):
    root = tmp_path / "proy"
    _memoria_completa(root)
    (root / "memoria" / "estado.md").write_text(f"clave: {CLAVE_FALSA}\nsigue\n", encoding="utf-8")
    _motor().add_decision(root, "Acceso", "Usar api_key=Xy12345678abcdef en pruebas", git=False, reindex=False)
    res = exportar.exportar(root, tmp_path / "s.oamf.json", sin_secretos=True)
    texto = (tmp_path / "s.oamf.json").read_text(encoding="utf-8")
    assert CLAVE_FALSA not in texto and "Xy12345678abcdef" not in texto
    assert exportar.MARCA_SECRETO in texto and res["redactados"] >= 2
    paquete = json.loads(texto)
    assert paquete["filtros"]["secretos"] == "redactados" and v.validar(paquete) == []


def _enlace(destino: Path, enlace: Path, carpeta: bool = False) -> None:
    try:
        os.symlink(destino, enlace, target_is_directory=carpeta)
    except (OSError, NotImplementedError):
        pytest.skip("este sistema no permite crear enlaces simbolicos")


def test_enlace_simbolico_en_notas_se_rechaza(tmp_path):
    root = tmp_path / "proy"
    _memoria_completa(root)
    fuera = tmp_path / "secreto.md"
    fuera.write_text("fuera del proyecto\n", encoding="utf-8")
    _enlace(fuera, root / "memoria" / "notas" / "enlace.md")
    with pytest.raises(v.OamfError, match="[Ee]nlace"):
        exportar.construir_paquete(root)


def test_carpeta_enlazada_en_notas_se_rechaza(tmp_path):
    root = tmp_path / "proy"
    _memoria_completa(root)
    (tmp_path / "otra").mkdir()
    _enlace(tmp_path / "otra", root / "memoria" / "notas" / "otra", carpeta=True)
    with pytest.raises(v.OamfError, match="[Ee]nlace"):
        exportar.construir_paquete(root)


def test_importar_rechaza_destino_enlazado(tmp_path):
    _memoria_completa(tmp_path / "proy")
    paquete, _ = exportar.construir_paquete(tmp_path / "proy")
    (tmp_path / "real").mkdir()
    (tmp_path / "dest").mkdir()
    _enlace(tmp_path / "real", tmp_path / "dest" / "memoria", carpeta=True)
    with pytest.raises(v.OamfError, match="enlace"):
        importar_paquete(paquete, tmp_path / "dest")


def test_topes_de_tamano(tmp_path, monkeypatch):
    grande = tmp_path / "grande.oamf.json"
    grande.write_text(json.dumps({"oamf_version": "0.1", "relleno": "x" * 2048}), encoding="utf-8")
    monkeypatch.setattr(v, "MAX_PAQUETE_BYTES", 1024)
    assert v.validar_archivo(grande)[0]["codigo"] == "lectura"
    root = tmp_path / "proy"
    (root / "memoria").mkdir(parents=True)
    (root / "memoria" / "estado.md").write_text("x" * 2048, encoding="utf-8")
    monkeypatch.setattr(exportar, "MAX_ARTEFACTO_BYTES", 1024)
    with pytest.raises(v.OamfError, match="supera"):
        exportar.construir_paquete(root)


def test_archivo_no_utf8_se_rechaza(tmp_path):
    root = tmp_path / "proy"
    (root / "memoria").mkdir(parents=True)
    (root / "memoria" / "lecciones.md").write_bytes("leccion".encode("utf-16"))
    with pytest.raises(v.OamfError, match="UTF-8"):
        exportar.construir_paquete(root)


# ---------------------------------------------------------------------------------------------------------------
# Consola real
# ---------------------------------------------------------------------------------------------------------------

def _cli(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(RAIZ / "certeza.py"), "exportar", *args], capture_output=True,
                          text=True, encoding="utf-8", timeout=180, cwd=str(RAIZ))


def test_cli_exportar_validar_e_importar(tmp_path):
    origen = tmp_path / "proy"
    _memoria_completa(origen)
    salida = tmp_path / "salida.oamf.json"
    r = _cli("--formato", "oamf", "--carpeta", str(origen), "--salida", str(salida), "--incluir-cuarentena", "--json")
    assert r.returncode == 0, r.stderr
    datos = json.loads(r.stdout)
    assert datos["ok"] and datos["notas"] == 4 and datos["decisiones"] >= 5

    r = _cli("validar", str(salida))
    assert r.returncode == 0 and "valido" in r.stdout.lower()

    r = _cli("importar", str(salida), "--destino", str(tmp_path / "copia"))
    assert r.returncode == 0, r.stderr
    copia, orig = _archivos(tmp_path / "copia" / "memoria"), _archivos(origen / "memoria")
    assert copia.keys() == orig.keys() and copia["estado.md"] == orig["estado.md"]
    # Por consola el paquete es ajeno: decisiones y notas entran en cuarentena, sin confirmaciones.
    m = _motor()
    assert {r.get("confianza") for r in m.read_decisions_raw(tmp_path / "copia")[0]} == {"cuarentena"}
    assert all(b"confianza: cuarentena" in v for k, v in copia.items() if k.startswith("notas/"))

    r = _cli("importar", str(salida), "--destino", str(tmp_path / "copia"))
    assert r.returncode == 1 and "vacia" in r.stderr

    r = _cli("--carpeta", str(origen), "--salida", str(salida))
    assert r.returncode == 1 and "sobrescribe" in r.stderr


def test_cli_validar_rechaza_un_caso_invalido_y_bloquea_secretos(tmp_path):
    r = _cli("validar", str(CONF / "invalidos" / "ruta-traversal.json"), "--json")
    assert r.returncode == 1
    assert "ruta_peligrosa" in {e["codigo"] for e in json.loads(r.stdout)["errores"]}

    root = tmp_path / "proy"
    _memoria_completa(root)
    (root / "memoria" / "estado.md").write_text(f"token: {CLAVE_FALSA}\n", encoding="utf-8")
    r = _cli("--carpeta", str(root), "--salida", str(tmp_path / "x.oamf.json"))
    assert r.returncode == 1 and "estado.md:1" in r.stderr and CLAVE_FALSA not in r.stderr + r.stdout
    assert not (tmp_path / "x.oamf.json").exists()

    r = _cli("validar")
    assert r.returncode == 2


def test_validador_independiente_por_consola():
    r = subprocess.run([sys.executable, "-I", str(RAIZ / "formato" / "validar.py"),
                        str(CONF / "validos" / "completo.json")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([sys.executable, "-I", str(CONF / "ejecutar.py")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
