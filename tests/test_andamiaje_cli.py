"""Andamiaje de la CLI (L00): comandos/ con descubrimiento, alias en ingles, --lang, vocabulario,
.gitattributes alineado, hook pre-tool preparado y wheel con los datos nuevos."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

import certeza
import comandos
from comandos import i18n
from conftest import crear_proyecto

RAIZ = Path(__file__).resolve().parents[1]
LINEAS_NUEVAS = ["lecciones.md merge=union", "firmas.jsonl merge=union"]


def _cli(*args: str, cwd: Path = RAIZ, **env_extra: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("CERTEZA_LANG", "LANG", "LC_ALL")}
    env.update(env_extra)
    return subprocess.run([sys.executable, str(RAIZ / "certeza.py"), *args], cwd=cwd, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)


@pytest.fixture
def idioma_limpio(monkeypatch):
    monkeypatch.delenv("CERTEZA_LANG", raising=False)
    monkeypatch.delenv("LANG", raising=False)
    monkeypatch.setattr(i18n, "_idioma", "")
    yield


# ---------------------------------------------------------------------
# F17: .gitattributes en los dos sitios y propagar
# ---------------------------------------------------------------------
def test_gitattributes_de_plantilla_coincide_con_el_requerido():
    lineas = [l for l in (RAIZ / "plantilla" / ".gitattributes").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert lineas == certeza.GITATTRIBUTES_REQUERIDO
    for nueva in LINEAS_NUEVAS:
        assert nueva in lineas


def test_propagar_dry_run_solo_anade_las_dos_lineas_nuevas_de_gitattributes(tmp_path):
    carpeta = crear_proyecto(tmp_path, "previo")
    certeza.propagar_proyecto(carpeta, dry_run=False)  # al dia con todo lo demas
    ga = carpeta / "memoria" / ".gitattributes"
    ga.write_text("*.sh text eol=lf\ndecisiones.jsonl merge=union\n", encoding="utf-8")  # como lo dejaba la version anterior
    antes = {p: p.read_bytes() for p in carpeta.rglob("*") if p.is_file() and ".mem" not in p.parts}

    r = _cli("propagar", "--proyecto", str(carpeta), "--dry-run")

    assert r.returncode == 0, r.stdout + r.stderr
    cambios = [l.strip()[2:] for l in r.stdout.splitlines() if l.strip().startswith("- ")]
    assert cambios == [f".gitattributes: anadidas {', '.join(LINEAS_NUEVAS)}"], r.stdout
    assert {p: p.read_bytes() for p in antes} == antes, "--dry-run no escribe nada"
    certeza.propagar_proyecto(carpeta, dry_run=False)
    assert ga.read_text(encoding="utf-8").splitlines() == certeza.GITATTRIBUTES_REQUERIDO


# ---------------------------------------------------------------------
# Hooks: pre-tool reconocido pero no instalado ni exigido
# ---------------------------------------------------------------------
def test_pre_tool_es_hook_gestionado_pero_doctor_no_lo_exige(tmp_path):
    assert "pre-tool" in certeza.HOOK_SUBCOMANDOS
    assert certeza.MANAGED_HOOK_RE.search('python "$CLAUDE_PROJECT_DIR/memoria/mem.py" pre-tool')
    assert certeza._hook_gestionado({"command": "python memoria/mem.py pre-tool"})
    plantilla = (RAIZ / "plantilla" / "hooks-claude.json").read_text(encoding="utf-8")
    assert "pre-tool" not in plantilla, "pre-tool aun no se instala en ningun proyecto"
    assert "pre-tool" not in certeza._hooks_exigidos()
    assert set(certeza._hooks_exigidos()) == {"session-start", "pre-compact", "hook-check"}

    carpeta = crear_proyecto(tmp_path, "tienda")
    certeza.propagar_proyecto(carpeta, dry_run=False)
    diag = certeza.diagnosticar_proyecto(carpeta)
    assert not [a for a in diag["avisos"] if "Hooks Claude" in a], diag["avisos"]
    assert "Hooks Claude al dia" in diag["ok"]


# ---------------------------------------------------------------------
# comandos/: extraccion, re-exportacion y descubrimiento
# ---------------------------------------------------------------------
def test_comandos_extraidos_siguen_en_certeza():
    from comandos import doctor, montar, nube

    assert certeza.cmd_montar is montar.cmd_montar
    assert certeza.cmd_doctor is doctor.cmd_doctor
    assert certeza.diagnosticar_proyecto is doctor.diagnosticar_proyecto
    assert certeza.cmd_nube is nube.cmd_nube
    for nombre in ("_nube_configurar", "_nube_espejo", "_nube_espejo_sincronizar", "_nube_estado", "_imprimir_res",
                   "_carpeta_de", "SILENCIABLES", "imprimir_diagnostico", "USO_ETIQUETA"):
        assert hasattr(certeza, nombre), nombre
    # Subconjunto: las oleadas futuras pueden anadir comandos sin romper esta prueba.
    base = {"comandos.clave", "comandos.conectar", "comandos.demo", "comandos.doctor", "comandos.montar",
            "comandos.nube", "comandos.politica", "comandos.relevo", "comandos.ver"}
    assert base <= {m.__name__ for m in comandos.descubrir()}


def test_un_parche_sobre_certeza_llega_a_los_comandos_extraidos(monkeypatch, capsys, tmp_path):
    vistos = []
    monkeypatch.setattr(certeza, "diagnosticar_proyecto",
                        lambda c: vistos.append(c) or {"nombre": "x", "ruta": str(c), "nota": 100, "estado": "correcto",
                                                       "avisos": [], "ok": []})
    with pytest.raises(SystemExit) as fin:
        certeza.cmd_doctor(argparse.Namespace(carpeta=str(tmp_path), todos=False, json=True))
    assert fin.value.code == 0
    assert vistos == [tmp_path]
    assert json.loads(capsys.readouterr().out)["nombre"] == "x"


def test_cargar_un_comando_antes_que_certeza_no_rompe_la_importacion():
    codigo = ("import sys; sys.path.insert(0, sys.argv[1]); import comandos.nube, comandos.doctor, comandos.montar; "
              "import certeza; assert certeza.cmd_nube is comandos.nube.cmd_nube; print('ok')")
    r = subprocess.run([sys.executable, "-c", codigo, str(RAIZ)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr


def test_copia_de_certeza_cargada_desde_archivo_sigue_funcionando(tmp_path):
    spec = importlib.util.spec_from_file_location("certeza_copia_l00", RAIZ / "certeza.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["certeza_copia_l00"] = mod
    try:
        spec.loader.exec_module(mod)
        carpeta = crear_proyecto(tmp_path, "copia")
        assert mod.diagnosticar_proyecto(carpeta)["existe"] is True
    finally:
        sys.modules.pop("certeza_copia_l00", None)


def test_un_modulo_nuevo_anade_su_subcomando_sin_tocar_certeza(monkeypatch, capsys):
    llamadas = []

    def registrar(sub):
        sub.add_parser("saludo", help="Prueba").add_argument("--nombre", default="mundo")

    falso = types.SimpleNamespace(__name__="comandos.saludo", registrar=registrar,
                                  ejecutar=lambda args: llamadas.append(args.nombre))
    reales = comandos.descubrir()
    monkeypatch.setattr(comandos, "descubrir", lambda: reales + [falso])
    monkeypatch.setattr(sys, "argv", ["certeza", "saludo", "--nombre", "ana"])
    certeza.main()
    assert llamadas == ["ana"]


# ---------------------------------------------------------------------
# Alias en ingles y --lang
# ---------------------------------------------------------------------
@pytest.mark.parametrize("alias, funcion, extra", [
    ("init", "cmd_montar", ["X"]),
    ("status", "cmd_estado", []),
    ("pulse", "cmd_pulso", []),
    ("ask-all", "cmd_ask_todos", ["tema"]),
])
def test_alias_en_ingles_llaman_al_mismo_comando(monkeypatch, alias, funcion, extra):
    llamadas = []
    monkeypatch.setattr(certeza, funcion, lambda args: llamadas.append(args))
    monkeypatch.setattr(sys, "argv", ["certeza", alias, *extra])
    certeza.main()
    assert len(llamadas) == 1


def test_help_muestra_alias_y_lang_con_codigo_cero():
    r = _cli("--help")
    assert r.returncode == 0, r.stderr
    for texto in ("montar (init)", "estado (status)", "pulso (pulse)", "ask-all", "--lang {es,en}"):
        assert texto in r.stdout, texto
    assert _cli("--lang", "fr", "listar").returncode == 2  # argparse rechaza un idioma desconocido


def test_lang_y_entorno_eligen_el_idioma_de_los_mensajes_nuevos(tmp_path):
    vacia = tmp_path / "vacia"
    vacia.mkdir()
    es = _cli("status", str(vacia))
    en = _cli("--lang", "en", "status", str(vacia))
    por_entorno = _cli("estado", str(vacia), CERTEZA_LANG="en")
    por_lang = _cli("estado", str(vacia), LANG="en_US.UTF-8")
    assert es.returncode == en.returncode == por_entorno.returncode == por_lang.returncode == 2
    assert "no tiene memoria/mem.py" in es.stderr
    assert "no tiene memoria/mem.py" in por_lang.stderr, "LANG del sistema no cambia el idioma (runners de CI)"
    for r in (en, por_entorno):
        assert "has no memoria/mem.py" in r.stderr and "certeza init" in r.stderr
    gana_la_opcion = _cli("--lang", "es", "estado", str(vacia), CERTEZA_LANG="en")
    assert "no tiene memoria/mem.py" in gana_la_opcion.stderr


def test_init_y_status_de_punta_a_punta(tmp_path):
    carpeta = tmp_path / "nuevo"
    r = _cli("init", str(carpeta), "--tipo", "general")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (carpeta / "memoria" / "estado.md").is_file()
    st = _cli("status", str(carpeta), "--json")
    assert st.returncode == 0, st.stdout + st.stderr
    assert "indice" in json.loads(st.stdout)


# ---------------------------------------------------------------------
# i18n y vocabulario (F04 base, F36 datos)
# ---------------------------------------------------------------------
def test_deteccion_de_idioma(monkeypatch, idioma_limpio):
    assert i18n.idioma() == "es"
    monkeypatch.setenv("LANG", "C.UTF-8")
    assert i18n.idioma() == "es"
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert i18n.idioma() == "es", "LANG del sistema no cuenta: solo --lang o CERTEZA_LANG"
    monkeypatch.setenv("CERTEZA_LANG", "en")
    assert i18n.idioma() == "en"
    monkeypatch.setenv("CERTEZA_LANG", "es")
    assert i18n.idioma() == "es"
    assert i18n.fijar_idioma("en") == "en", "--lang manda sobre el entorno"
    assert i18n.fijar_idioma("xx") == "es", "un idioma desconocido vuelve a la deteccion"


def test_t_traduce_rellena_y_cae_al_espanol(monkeypatch, idioma_limpio):
    assert set(i18n.MENSAJES["es"]) == set(i18n.MENSAJES["en"]), "cada mensaje nuevo nace en los dos idiomas"
    assert i18n.t("estado.sin_memoria", carpeta="X").startswith("[ERROR] X no tiene")
    assert i18n.t("estado.sin_memoria", lang="en", carpeta="X").startswith("[ERROR] X has no")
    monkeypatch.setitem(i18n.MENSAJES["es"], "prueba.solo_es", "Hay {n} {v[decisiones]}")
    assert i18n.t("prueba.solo_es", lang="en", n=2) == "Hay 2 Decisions", "sin traduccion usa el espanol"
    assert i18n.t("prueba.solo_es", n=2, modo="usuario") == "Hay 2 Acuerdos"
    assert i18n.t("clave.que.no.existe") == "clave.que.no.existe"


def test_vocabulario_tecnico_y_de_usuario():
    datos = json.loads((RAIZ / "plantilla" / "vocabulario.json").read_text(encoding="utf-8"))
    assert set(datos) == set(i18n.IDIOMAS)
    assert set(datos["es"]) == set(datos["en"]) >= {"decisiones", "estado", "notas", "lecciones"}
    for lang in i18n.IDIOMAS:
        for formas in datos[lang].values():
            assert set(formas) == set(i18n.MODOS) and all(formas.values())
    assert i18n.termino("decisiones", "usuario", "es") == "Acuerdos"
    assert i18n.termino("estado", "usuario", "es") == "Pendientes"
    assert i18n.termino("notas", "usuario", "es") == "Expedientes / Notas"
    assert i18n.termino("lecciones", "usuario", "es") == "Reglas aprendidas"
    assert i18n.termino("decisiones", "tecnico", "en") == "Decisions"
    assert i18n.termino("desconocido") == "desconocido"


# ---------------------------------------------------------------------
# Empaquetado: pyproject y wheel
# ---------------------------------------------------------------------
def _setuptools_valido() -> bool:
    try:
        import setuptools
    except ImportError:
        return False
    return int(setuptools.__version__.split(".")[0]) >= 77


def test_pyproject_registra_paquetes_nuevos_y_datos():
    texto = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    st = texto.split("[tool.setuptools]", 1)[1].split("\n[tool.pytest", 1)[0]
    assert '"mcp_accesos"' in st
    for paquete in ("comandos", "importadores", "visor", "formato"):
        assert f'"{paquete}"' in st and (RAIZ / paquete / "__init__.py").is_file(), paquete
    for patron in ('".gitattributes"', '"vocabulario.json"', '"perfiles/*.json"', '"perfiles/expediente/*"',
                   '"candados/*"', '"demo/*"', 'visor = ["*.html"]',
                   'formato = ["*", "conformidad/*", "conformidad/validos/*", "conformidad/invalidos/*"]'):
        assert patron in st, patron
    assert "dependencies = []" in texto


@pytest.mark.skipif(not _setuptools_valido(), reason="requiere setuptools>=77 para construir el wheel")
def test_wheel_lleva_gitattributes_vocabulario_y_paquetes_nuevos(tmp_path):
    fuera = {".git", "memoria", "tests", "docs", "servidor", "build", "dist", ".pytest_cache", ".claude", ".agents"}
    copia = tmp_path / "src"

    def ignorar(carpeta, nombres):
        nivel_superior = Path(carpeta).resolve() == RAIZ
        return [n for n in nombres if (nivel_superior and n in fuera) or n == "__pycache__" or n.endswith(".egg-info")]

    shutil.copytree(RAIZ, copia, ignore=ignorar)
    salida = tmp_path / "dist"
    salida.mkdir()
    codigo = "import sys; from setuptools import build_meta as b; print(b.build_wheel(sys.argv[1]))"
    r = subprocess.run([sys.executable, "-c", codigo, str(salida)], cwd=copia, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    rueda = next(salida.glob("*.whl"))
    with zipfile.ZipFile(rueda) as z:
        nombres = set(z.namelist())
    for esperado in ("plantilla/.gitattributes", "plantilla/vocabulario.json", "comandos/__init__.py",
                     "comandos/i18n.py", "comandos/montar.py", "comandos/doctor.py", "comandos/nube.py",
                     "comandos/conectar.py", "comandos/doctor_arreglos.py", "comandos/demo.py",
                     "comandos/relevo.py", "comandos/ver.py", "visor/plantilla.html",
                     "plantilla/perfiles/desarrollo.json", "plantilla/demo/estado.md",
                     "importadores/__init__.py", "visor/__init__.py", "formato/__init__.py", "mcp_accesos.py", "certeza.py"):
        assert esperado in nombres, esperado
    assert not [n for n in nombres if n.startswith(("servidor/", "certeza_server", "tests/", "memoria/"))]
