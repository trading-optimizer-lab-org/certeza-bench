import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import crear_proyecto, nota

RAIZ = Path(__file__).resolve().parents[1]
COMPROBAR = RAIZ / "comprobar.py"


@pytest.fixture(scope="module")
def ev():
    spec = importlib.util.spec_from_file_location("evaluar_mod", RAIZ / "evaluar.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _registro(*carpetas):
    entradas = [{"nombre": p.name, "ruta": str(p), "tipo": "general"} for p in carpetas]
    Path(os.environ["CERTEZA_PROYECTOS"]).write_text(json.dumps(entradas), encoding="utf-8")


def _comprobar(*args):
    return subprocess.run([sys.executable, str(COMPROBAR), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=dict(os.environ), timeout=120)


def test_dos_proyectos_sanos_se_comprueban_todos(tmp_path):
    _registro(crear_proyecto(tmp_path, "uno"), crear_proyecto(tmp_path, "dos"))
    r = _comprobar()
    assert r.returncode in (0, 1), r.stdout + r.stderr
    assert "Comprobados 2 de 2" in r.stdout


def test_registro_vacio_sin_carpetas_falla_con_codigo_2(tmp_path):
    Path(os.environ["CERTEZA_PROYECTOS"]).write_text("[]", encoding="utf-8")
    r = _comprobar()
    assert r.returncode == 2
    assert "[FALLO]" in r.stdout


def test_mem_py_que_falla_se_marca_como_fallo(tmp_path):
    sano = crear_proyecto(tmp_path, "sano")
    roto = crear_proyecto(tmp_path, "roto")
    (roto / "memoria" / "mem.py").write_text(
        "import sys; sys.stderr.write('boom'); sys.exit(7)\n", encoding="utf-8")
    _registro(sano, roto)
    r = _comprobar("--json")
    assert r.returncode == 2
    fila = next(p for p in json.loads(r.stdout)["proyectos"] if p["nombre"] == "roto")
    assert fila["estado"] == "fallo"
    assert any("boom" in e or "codigo 7" in e for e in fila["errores"])


def test_proyecto_sin_mem_py_es_incompleto(tmp_path):
    root = crear_proyecto(tmp_path, "sin-motor")
    (root / "memoria" / "mem.py").unlink()
    _registro(root)
    r = _comprobar("--json")
    assert r.returncode == 2
    assert json.loads(r.stdout)["proyectos"][0]["estado"] == "incompleto"


def test_secreto_en_nota_da_advertencia(tmp_path):
    root = crear_proyecto(tmp_path, "con-secreto")
    (root / "memoria" / "notas" / "x.md").write_text("token: abcd1234efgh5678\n", encoding="utf-8")
    _registro(root)
    r = _comprobar("--json")
    assert r.returncode == 1
    assert json.loads(r.stdout)["proyectos"][0]["estado"] == "advertencia"


def _bateria(dato, abst=100.0, n=200):
    return {"respondibles": {"dato_pct": dato, "con_dato": n, "dato_ok_n": round(dato * n / 100)},
            "abstencion": {"pct": abst}}


@pytest.mark.parametrize("abst", [0.0, 100.0])
def test_dos_ceros_nunca_pasan(ev, abst):
    veredicto = ev.diagnostico_sobreajuste(_bateria(0.0, abst), _bateria(0.0, abst))["veredicto"]
    assert veredicto.startswith("NO CONCLUYENTE")


def test_brecha_compatible_con_cero_no_da_veredicto(ev):
    d = ev.diagnostico_sobreajuste(_bateria(90), _bateria(88, 100))
    assert d["veredicto"].startswith("SIN VEREDICTO")
    assert d["ic95_brecha"][0] < 0 < d["ic95_brecha"][1]


def test_sin_sobreajuste_si_la_generica_es_claramente_mejor(ev):
    assert ev.diagnostico_sobreajuste(_bateria(70), _bateria(95, 100))["veredicto"] == "SIN SOBREAJUSTE DETECTADO"


def test_sobreajuste_si_la_brecha_supera_20(ev):
    assert ev.diagnostico_sobreajuste(_bateria(95), _bateria(70, 100))["veredicto"] == "SOBREAJUSTE"


def test_menos_de_30_preguntas_es_muestra_insuficiente(ev):
    d = ev.diagnostico_sobreajuste(_bateria(100, n=19), _bateria(70, 100, n=48))
    assert d["veredicto"].startswith("MUESTRA INSUFICIENTE")
    assert d["n_estandar"] == 19 and d["n_generica"] == 48


def test_generica_bajo_60_es_no_concluyente(ev):
    assert ev.diagnostico_sobreajuste(_bateria(95), _bateria(50, 100))["veredicto"].startswith("NO CONCLUYENTE")


def test_wilson_acota_bien_los_extremos(ev):
    lo, hi = ev.wilson(10, 10)
    assert 0.6 < lo < 0.8 and hi == pytest.approx(1.0)
    lo, hi = ev.wilson(0, 10)
    assert lo == pytest.approx(0.0) and 0.2 < hi < 0.4


def _mem_falso(respuestas):
    return SimpleNamespace(
        boot_check=lambda root: {"total_bytes": 100, "total_kb": 0.1},
        data_files=lambda root: ([], []),
        ask=lambda root, pregunta: respuestas[pregunta],
    )


def test_documento_1_usa_el_primer_resultado_real_de_ask(ev, tmp_path):
    ruido = {"id": "not-1", "file": "memoria/notas/ruido.md", "title": "ruido"}
    buena = {"id": "not-2", "file": "memoria/notas/buena.md", "title": "buena"}
    mem = _mem_falso({"q1": {"texto": "[not-1] ruido: nada", "top": ruido, "resultados": [ruido, buena],
                             "pasaje": "nada", "meta": {"capa": "lexica"}}})
    r = ev.evaluar_preguntas(tmp_path, mem, [{"tipo": "directa", "pregunta": "q1", "doc": "buena.md", "dato": "14,50"}])
    assert r["respondibles"]["documento_1_pct"] == 0.0
    assert r["respondibles"]["documento_k_pct"] == 100.0
    assert r["respondibles"]["dato_pct"] == 0.0


def test_valor_prohibido_cuenta_como_fallo_aunque_el_dato_este(ev, tmp_path):
    doc = {"id": "dec-new", "file": "memoria/decisiones.jsonl", "title": "x"}
    mem = _mem_falso({"q9": {"texto": "[dec-new] x: SQLite | +dec-old", "top": doc, "resultados": [doc],
                             "pasaje": "SQLite", "meta": {"capa": "lexica"}}})
    r = ev.evaluar_preguntas(tmp_path, mem, [{"tipo": "directa", "pregunta": "q9", "doc": "dec-new",
                                              "dato": "SQLite", "prohibido": ["dec-old"]}])
    assert r["respondibles"]["dato_pct"] == 0.0
    assert r["respondibles"]["prohibidos_colados"] == 1


def test_abstencion_acierta_solo_si_ask_no_devuelve_top(ev, tmp_path):
    vacio = {"texto": "Sin resultados.", "top": None, "resultados": [], "pasaje": "", "meta": {"capa": "lexica"}}
    mem = _mem_falso({"q": vacio})
    r = ev.evaluar_preguntas(tmp_path, mem, [{"tipo": "sin_respuesta", "pregunta": "q"}])
    assert r["abstencion"]["pct"] == 100.0

    doc = {"id": "a", "file": "memoria/notas/a.md", "title": "a"}
    con_top = {"texto": "[a] a: algo", "top": doc, "resultados": [doc], "pasaje": "algo", "meta": {"capa": "lexica"}}
    mem = _mem_falso({"q": con_top})
    r = ev.evaluar_preguntas(tmp_path, mem, [{"tipo": "sin_respuesta", "pregunta": "q"}])
    assert r["abstencion"]["pct"] == 0.0


def test_proyecto_real_sin_examen_es_solo_historico(ev, tmp_path):
    root = crear_proyecto(tmp_path, "real")
    r = ev.evaluar_proyecto_real(root)
    assert r.get("solo_historico") is True
    assert "con_resultados_pct" in r["historico"]
    assert "acierto" not in r["historico"]


def test_dato_estricto_exige_documento_correcto_primero(ev, tmp_path):
    ruido = {"id": "not-1", "file": "memoria/notas/ruido.md", "title": "ruido"}
    buena = {"id": "not-2", "file": "memoria/notas/buena.md", "title": "buena"}
    mem = _mem_falso({"q1": {"texto": "[not-1] ruido: cuesta 14,50 | +not-2", "top": ruido,
                             "resultados": [ruido, buena], "pasaje": "cuesta 14,50", "meta": {"capa": "lexica"}}})
    r = ev.evaluar_preguntas(tmp_path, mem, [{"tipo": "directa", "pregunta": "q1", "doc": "buena.md", "dato": "14,50"}])
    assert r["respondibles"]["dato_pct"] == 0.0
    assert r["respondibles"]["dato_laxo_pct"] == 100.0


def test_dato_estricto_busca_en_el_pasaje_no_en_la_cabecera(ev, tmp_path):
    buena = {"id": "not-2", "file": "memoria/notas/buena.md", "title": "tarifa 14,50"}
    mem = _mem_falso({"q1": {"texto": "[not-2] tarifa 14,50: nada util", "top": buena, "resultados": [buena],
                             "pasaje": "nada util", "meta": {"capa": "lexica"}}})
    r = ev.evaluar_preguntas(tmp_path, mem, [{"tipo": "directa", "pregunta": "q1", "doc": "buena.md", "dato": "14,50"}])
    assert r["respondibles"]["documento_1_pct"] == 100.0
    assert r["respondibles"]["dato_pct"] == 0.0
    assert r["respondibles"]["dato_laxo_pct"] == 100.0


def test_motor_mudo_saca_100_en_abstencion_pero_avisa(ev, tmp_path):
    vacio = {"texto": "Sin resultados.", "top": None, "resultados": [], "pasaje": "", "meta": {"capa": "lexica"}}
    mem = _mem_falso({"q1": vacio, "q2": vacio})
    r = ev.evaluar_preguntas(tmp_path, mem, [{"tipo": "directa", "pregunta": "q1", "doc": "a.md", "dato": "x"},
                                             {"tipo": "sin_respuesta", "pregunta": "q2"}])
    assert r["abstencion"]["pct"] == 100.0
    assert r["respondibles"]["respondidas_pct"] == 0.0
    assert any("ninguna pregunta respondible" in a for a in r["avisos"])


@pytest.mark.parametrize("preguntas, fragmento", [
    ([{"tipo": "directa", "pregunta": "a", "doc": "a.md"}, {"tipo": "raro", "pregunta": "b", "doc": "b.md"}],
     "pregunta 2"),
    ([{"tipo": "directa", "pregunta": "a"}], "pregunta 1: falta 'doc'"),
    ([{"tipo": "directa", "pregunta": "a", "doc": "a.md", "dato": 14.5}], "pregunta 1: 'dato'"),
    ([{"tipo": "directa", "pregunta": "", "doc": "a.md"}], "pregunta 1: falta 'pregunta'"),
    ({"no": "lista"}, "lista"),
])
def test_esquema_de_preguntas_invalido_da_error_con_numero(ev, tmp_path, preguntas, fragmento):
    with pytest.raises(ValueError, match=fragmento):
        ev.validar_preguntas(preguntas)


def test_esquema_valido_y_legado_esperado_se_aceptan(ev):
    ev.validar_preguntas([{"tipo": "directa", "pregunta": "a", "doc": "a.md", "dato": ["x", "y"]},
                          {"pregunta": "b", "esperado": "b.md"}, {"tipo": "sin_respuesta", "pregunta": "c"}])


def test_log_cuenta_las_lineas_descartadas(ev, tmp_path):
    root = crear_proyecto(tmp_path, "con-log")
    log = root / "memoria" / ".mem" / "query.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    buena = "\t".join(["v2", "2026-12-01", "ask", "2", "10", "lexica", "5", "abc", "x"])
    log.write_text(f"{buena}\nbasura sin tabs\nv1\tvieja\n\n", encoding="utf-8")
    r = ev.evaluar_proyecto_real(root)
    assert r["historico"]["consultas"] == 1
    assert r["historico"]["lineas_descartadas"] == 2


def test_examen_externo_por_variable_de_entorno(ev, tmp_path, monkeypatch):
    examen = {
        "archivos": {"memoria/notas/tarifas.md": "---\nname: tarifas\nconfirmada: 2026-12-01\nfuente: x\n---\n"
                                                 "Envio urgente nacional: 14,50 EUR.\n"},
        "decisiones": [{"id": "v1", "title": "Transportista", "decision": "Enviar con Seur"},
                       {"id": "v2", "title": "Transportista actual", "decision": "Enviar con GLS", "sustituye": "v1"}],
        "preguntas": [{"tipo": "directa", "pregunta": "envio urgente", "doc": "tarifas.md", "dato": "14,50"},
                      {"tipo": "cambio", "pregunta": "transportista actual", "doc": "@v2", "dato": "GLS",
                       "prohibido": ["@v1", "Seur"]}],
    }
    ruta = tmp_path / "examen.json"
    ruta.write_text(json.dumps(examen), encoding="utf-8")
    monkeypatch.setenv("CERTEZA_EXAMEN_EXTERNO", str(ruta))
    r = ev.ejecutar_examen_externo()
    assert r["nombre"].startswith("EXAMEN EXTERNO")
    assert r["respondibles"]["n"] == 2
    assert r["respondibles"]["documento_1_pct"] == 100.0


def test_sin_examen_externo_devuelve_none(ev, monkeypatch):
    monkeypatch.delenv("CERTEZA_EXAMEN_EXTERNO", raising=False)
    assert ev.ejecutar_examen_externo() is None


def test_examen_externo_rechaza_archivos_fuera_del_corpus(ev, tmp_path, monkeypatch):
    ruta = tmp_path / "examen.json"
    ruta.write_text(json.dumps({"archivos": {"../fuera.md": "x"}, "preguntas": []}), encoding="utf-8")
    monkeypatch.setenv("CERTEZA_EXAMEN_EXTERNO", str(ruta))
    with pytest.raises(ValueError, match="fuera"):
        ev.ejecutar_examen_externo()


def test_examen_de_desarrollo_no_se_llama_secreto(ev):
    r = ev.ejecutar_examen_desarrollo()
    assert "no secreto" in r["nombre"].lower()
    assert not r["nombre"].startswith("EXAMEN SECRETO")


@pytest.fixture
def comp():
    spec = importlib.util.spec_from_file_location("comprobar_mod", COMPROBAR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git_repo(root: Path, gitignore: str) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
    (root / ".gitignore").write_text(gitignore, encoding="utf-8")


def test_repo_publico_comprueba_varios_archivos_de_memoria(comp, tmp_path, monkeypatch):
    root = crear_proyecto(tmp_path, "publico")
    _git_repo(root, "memoria/estado.md\n")
    monkeypatch.setattr(comp, "es_publico", lambda p: True)
    r = comp.comprobar_proyecto(root)
    assert r["estado"] == "fallo"
    assert any("lecciones.md" in e for e in r["errores"])


def test_repo_publico_con_memoria_excluida_no_falla(comp, tmp_path, monkeypatch):
    root = crear_proyecto(tmp_path, "publico-ok")
    _git_repo(root, "memoria/\n")
    monkeypatch.setattr(comp, "es_publico", lambda p: True)
    r = comp.comprobar_proyecto(root)
    assert not any("PELIGRO" in e for e in r["errores"]), r["errores"]


def test_saltar_check_public_lo_avisa(tmp_path):
    _registro(crear_proyecto(tmp_path, "uno"))
    r = _comprobar("--sin-check-public")
    assert "sin comprobar" in r.stdout.lower()


def test_comprobar_usa_lint_completo(tmp_path):
    root = crear_proyecto(tmp_path, "vieja")
    nota(root, "vieja.md", "Dato antiguo.", name="vieja", confirmada="2020-01-01", fuente="x")
    _registro(root)
    r = _comprobar("--json")
    assert any("REVISAR" in a for a in json.loads(r.stdout)["proyectos"][0]["avisos"])


def test_extremo_a_extremo_con_el_motor_real(ev, tmp_path):
    root = crear_proyecto(tmp_path, "tarifas")
    nota(root, "tarifas.md", "Envío urgente nacional: 14,50 EUR.",
         name="tarifas", confirmada="2026-12-01", fuente="x")
    mem = ev.cargar_modulo_mem(root / "memoria" / "mem.py")
    mem.build_index(root)
    r = ev.evaluar_preguntas(root, mem, [{"tipo": "directa", "pregunta": "envío urgente",
                                          "doc": "tarifas.md", "dato": "14,50"}])
    assert r["respondibles"]["dato_pct"] == 100.0


def test_fallo_de_la_capa_semantica_no_pasa_por_abstencion_limpia(ev, tmp_path):
    vacio = {"texto": "Sin resultados.", "top": None, "resultados": [], "pasaje": "",
             "meta": {"capa": "ninguna", "semantica": "error", "semantica_error": "dll rota"}}
    r = ev.evaluar_preguntas(tmp_path, _mem_falso({"q": vacio}), [{"tipo": "sin_respuesta", "pregunta": "q"}])
    assert any("capa semantica fallo en 1" in a for a in r["avisos"])


def test_clave_mal_escrita_en_una_pregunta_es_un_error(ev):
    """Con "prohibidos" el valor viejo no se castigaria y la pregunta puntuaria de mas."""
    with pytest.raises(ValueError, match="pregunta 1: clave.*prohibidos"):
        ev.validar_preguntas([{"tipo": "cambio", "pregunta": "a", "doc": "a.md", "dato": "GLS", "prohibidos": ["Seur"]}])


def test_examen_externo_con_bom_y_extra_dirs_dentro_del_corpus(ev, tmp_path, monkeypatch):
    examen = {"config": {"extra_dirs": ["guia"]},
              "archivos": {"guia/tarifas.md": "Envio urgente nacional: 14,50 EUR.\n"},
              "preguntas": [{"tipo": "directa", "pregunta": "envio urgente", "doc": "tarifas.md", "dato": "14,50"}]}
    ruta = tmp_path / "examen.json"
    ruta.write_text(json.dumps(examen), encoding="utf-8-sig")  # el Bloc de notas antiguo guarda con BOM
    monkeypatch.setenv("CERTEZA_EXAMEN_EXTERNO", str(ruta))
    assert ev.ejecutar_examen_externo()["respondibles"]["n"] == 1
    examen["config"]["extra_dirs"] = ["../fuera-del-corpus"]
    ruta.write_text(json.dumps(examen), encoding="utf-8")
    with pytest.raises(ValueError, match="extra_dirs fuera"):
        ev.ejecutar_examen_externo()


def test_todos_sigue_tras_un_proyecto_con_mem_py_roto(ev, tmp_path):
    roto = crear_proyecto(tmp_path, "roto")
    (roto / "memoria" / "mem.py").write_text("raise RuntimeError('motor roto')\n", encoding="utf-8")
    r = ev._evaluar_sin_cortar(roto)
    assert r["nombre"] == "roto" and "motor roto" in r["error"]


# Ronda 14 del bucle
def test_brecha_pequena_pero_real_no_es_sin_sobreajuste(ev):
    d = ev.diagnostico_sobreajuste(_bateria(90, n=400), _bateria(80, 100, n=400))
    assert d["ic95_brecha"][0] > 0
    assert d["veredicto"].startswith("SOBREAJUSTE LEVE")


def test_preguntas_que_no_existen_es_un_error(ev, tmp_path):
    root = crear_proyecto(tmp_path, "real")
    r = ev.evaluar_proyecto_real(root, tmp_path / "no-existe.json")
    assert "no existe" in r["error"]


def test_sin_consultas_el_ahorro_no_se_mide(ev, tmp_path):
    r = ev.evaluar_preguntas(tmp_path, _mem_falso({}), [])
    assert r["tokens"]["ahorro_por_consulta_pct"] is None


def test_log_con_u2028_no_se_parte(ev, tmp_path):
    root = crear_proyecto(tmp_path, "con-log")
    log = root / "memoria" / ".mem" / "query.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    lineas = ["\t".join(["v2", "2026-12-01", "ask", "1", "10", "lexica", "5", "abc", q])
              for q in ("normal", "con separador")]
    log.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    r = ev.evaluar_proyecto_real(root)
    assert r["historico"]["consultas"] == 2 and r["historico"]["lineas_descartadas"] == 0


def test_variables_que_cambian_el_motor_se_avisan(tmp_path):
    env = dict(os.environ, MEM_NO_RERANK="1")
    r = subprocess.run([sys.executable, str(RAIZ / "evaluar.py"), "--proyecto", str(crear_proyecto(tmp_path, "p"))],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    assert "MEM_NO_RERANK=1" in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="la clase de prioridad solo existe en Windows")
def test_prioridad_baja_deja_el_proceso_por_debajo_de_lo_normal():
    # Candado del 2026-12-09: sin restype/argtypes el handle se truncaba en 64 bits y el proceso seguia en Normal.
    codigo = ("import ctypes, sys; sys.path.insert(0, sys.argv[1]); import evaluar; evaluar.prioridad_baja(); "
              "k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = ctypes.c_void_p; "
              "k.GetPriorityClass.argtypes = [ctypes.c_void_p]; print(hex(k.GetPriorityClass(k.GetCurrentProcess())))")
    r = subprocess.run([sys.executable, "-c", codigo, str(RAIZ)], capture_output=True, text=True, encoding="utf-8")
    assert r.stdout.strip() == "0x4000", (r.stdout, r.stderr[-300:])  # BELOW_NORMAL_PRIORITY_CLASS
