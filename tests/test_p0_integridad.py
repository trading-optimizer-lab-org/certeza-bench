"""P0 de integridad: nube (restaurar y recuperar sin pisar ediciones), federacion (cobertura y pendientes),
automejora (mismos casos, veto absoluto, bloque propio) y propagacion de reglas (codigo de salida).

Todo determinista: sin red, sin modelos (llamar_modelo parcheado) y sin tocar el HOME real.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import textwrap
from pathlib import Path

import pytest

import federacion
import certeza
import nube
import registro
from conftest import crear_proyecto, nota
from fakes import FakeBackend
from nube import sincro as ns

RAIZ = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("automejora_p0", RAIZ / "automejora" / "automejora.py")
am = importlib.util.module_from_spec(_SPEC)
sys.modules["automejora_p0"] = am
_SPEC.loader.exec_module(am)


@pytest.fixture(autouse=True)
def aislar_localappdata(tmp_path, monkeypatch):
    # Los destinos de reglas y skills miran LOCALAPPDATA (Hermes): nunca el del equipo real.
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))


@pytest.fixture
def cfg():
    return {"backend": "github", "repo": "u/vault", "token": "t", "key": nube.generate_key_b64()}


@pytest.fixture
def be():
    return FakeBackend()


def leer(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


# =====================================================================
# 1. Nube: restaurar sin --forzar no pisa una edicion hecha durante la descarga
# =====================================================================
def test_restaurar_no_pisa_edicion_hecha_durante_la_descarga(tmp_path, cfg, be, monkeypatch):
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "registro-A.json"))
    a = crear_proyecto(tmp_path, "A")
    nota(a, "n.md", "Version uno.", name="n")
    ns.sync(a, "push", cfg=cfg, backend=be)
    rid = registro.remote_id_de(a)
    r1 = ns.read_remote(be, rid).leaves[0]
    nota(a, "n.md", "Version dos.", name="n")
    ns.sync(a, "push", cfg=cfg, backend=be)  # local == base: restaurar no exige --forzar

    original = ns.download
    llamadas = {"n": 0}

    def descarga_con_edicion(*args, **kw):
        out = original(*args, **kw)
        llamadas["n"] += 1
        if llamadas["n"] == 1:  # el usuario guarda mientras se descarga la revision
            nota(a, "n.md", "Edicion del usuario durante la descarga.", name="n")
        return out

    monkeypatch.setattr(ns, "download", descarga_con_edicion)
    res = ns.restore(a, r1, cfg=cfg, backend=be)
    assert res["codigo"] == ns.CONFLICTO and res["accion"] == "edicion_durante_restauracion"
    assert "Edicion del usuario" in leer(a, "memoria/notas/n.md")
    assert not ns.journal_path(a).exists() and not list((a / "memoria" / ".mem").glob("aplicando-*"))

    # Reintento sin --forzar: ahora hay cambios sin publicar y se protege igual.
    res2 = ns.restore(a, r1, cfg=cfg, backend=be)
    assert res2["accion"] == "cambios_sin_publicar"
    assert "Edicion del usuario" in leer(a, "memoria/notas/n.md")

    # Con --forzar se restaura, y la edicion queda en respaldos.
    res3 = ns.restore(a, r1, cfg=cfg, backend=be, forzar=True)
    assert res3["codigo"] == 0 and "Version uno" in leer(a, "memoria/notas/n.md")
    respaldos = a / "memoria" / ".mem" / "respaldos"
    assert any("Edicion del usuario" in p.read_text(encoding="utf-8") for p in respaldos.rglob("n.md"))
    # Repetir la misma restauracion es idempotente.
    assert ns.restore(a, r1, cfg=cfg, backend=be, forzar=True)["codigo"] == 0
    assert "Version uno" in leer(a, "memoria/notas/n.md")


# =====================================================================
# 2. Nube: recuperar una aplicacion interrumpida no pisa ediciones posteriores
# =====================================================================
class Muerte(BaseException):
    pass


def _aplicacion_cortada(a: Path, motor, monkeypatch) -> None:
    """Aplica x.md e y.md y muere al colocar el segundo (x ya colocado, y solo respaldado)."""
    original = motor._replace_retry
    colocados = {"n": 0}

    def muere(src, dst, tries=40):
        if "nuevo" in Path(src).parts:
            colocados["n"] += 1
            if colocados["n"] == 2:
                raise Muerte()
        return original(src, dst, tries)

    with monkeypatch.context() as mp:
        mp.setattr(motor, "_replace_retry", muere)
        mp.setattr(ns, "_rollback", lambda root, journal: [])  # el proceso muere sin deshacer
        with pytest.raises(Muerte):
            ns.apply_changes(a, {"memoria/notas/x.md": b"X remoto", "memoria/notas/y.md": b"Y remoto"}, [])
    assert ns.journal_path(a).exists()
    assert leer(a, "memoria/notas/x.md") == "X remoto" and not (a / "memoria/notas/y.md").exists()


def test_recuperar_no_pisa_edicion_posterior_al_corte(tmp_path, motor, monkeypatch):
    a = crear_proyecto(tmp_path, "A")
    (a / "memoria/notas/x.md").write_text("X local", encoding="utf-8")
    (a / "memoria/notas/y.md").write_text("Y local", encoding="utf-8")
    _aplicacion_cortada(a, motor, monkeypatch)

    (a / "memoria/notas/x.md").write_text("X editado a mano tras el corte", encoding="utf-8")
    msg = ns.recover(a)
    assert "deshizo" in msg and "CONFLICTO" in msg and "memoria/notas/x.md" in msg
    assert leer(a, "memoria/notas/x.md") == "X editado a mano tras el corte"  # no se pisa
    assert leer(a, "memoria/notas/y.md") == "Y local"  # lo no editado si se deshace
    respaldos = a / "memoria" / ".mem" / "respaldos"
    assert [p.read_text(encoding="utf-8") for p in respaldos.rglob("x.md")] == ["X local"]
    assert not ns.journal_path(a).exists() and not list((a / "memoria" / ".mem").glob("aplicando-*"))
    # Reintento idempotente: no queda nada que deshacer ni se toca nada.
    assert ns.recover(a) is None
    assert leer(a, "memoria/notas/x.md") == "X editado a mano tras el corte"
    assert leer(a, "memoria/notas/y.md") == "Y local"


def test_recuperar_sin_ediciones_deshace_todo(tmp_path, motor, monkeypatch):
    a = crear_proyecto(tmp_path, "A")
    (a / "memoria/notas/x.md").write_text("X local", encoding="utf-8")
    (a / "memoria/notas/y.md").write_text("Y local", encoding="utf-8")
    _aplicacion_cortada(a, motor, monkeypatch)
    msg = ns.recover(a)
    assert "deshizo" in msg and "CONFLICTO" not in msg
    assert leer(a, "memoria/notas/x.md") == "X local" and leer(a, "memoria/notas/y.md") == "Y local"


def test_conflicto_de_recuperacion_sale_como_aviso_visible(tmp_path, cfg, be, motor, monkeypatch):
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / "registro-A.json"))
    a = crear_proyecto(tmp_path, "A")
    (a / "memoria/notas/x.md").write_text("X local", encoding="utf-8")
    (a / "memoria/notas/y.md").write_text("Y local", encoding="utf-8")
    _aplicacion_cortada(a, motor, monkeypatch)
    (a / "memoria/notas/x.md").write_text("X editado", encoding="utf-8")
    res = ns.sync(a, "push", cfg=cfg, backend=be)
    assert any("CONFLICTO" in av for av in res.get("avisos") or [])
    assert "CONFLICTO" in res["recuperado"]
    assert leer(a, "memoria/notas/x.md") == "X editado"


def test_diario_con_huella_mal_formada_se_descarta(tmp_path):
    a = crear_proyecto(tmp_path, "A")
    ns.journal_path(a).parent.mkdir(parents=True, exist_ok=True)
    ns.journal_path(a).write_text(json.dumps({
        "op": "x", "fase": "colocando", "work": "aplicando-20261208-120000-abcdef",
        "targets": ["memoria/notas/x.md"], "existian": [], "escribe": ["memoria/notas/x.md"],
        "nuevo": {"memoria/notas/otra.md": "abc"}}), encoding="utf-8")
    assert "no valido" in ns.recover(a)


# =====================================================================
# 3. Federacion: cobertura parcial visible en ask-todos
# =====================================================================
def _proyecto_con_mem_falso(base: Path, nombre: str, codigo: str) -> dict:
    """ask-todos ya no ejecuta el mem.py del proyecto: el comportamiento simulado (acierto, cuelgue, error) lo
    ejecuta un motor maestro de prueba (fixture `motor_falso`) leyendo memoria/comportamiento.py del --root."""
    root = base / nombre
    (root / "memoria").mkdir(parents=True)
    (root / "memoria" / "comportamiento.py").write_text(textwrap.dedent(codigo), encoding="utf-8")
    return {"nombre": nombre, "ruta": str(root)}


@pytest.fixture
def motor_falso(tmp_path, monkeypatch):
    motor = tmp_path / "motor-maestro-falso.py"
    motor.write_text("import runpy, sys\n"
                     "root = sys.argv[sys.argv.index('--root') + 1]\n"
                     "runpy.run_path(root + '/memoria/comportamiento.py', run_name='__main__')\n", encoding="utf-8")
    monkeypatch.setattr(federacion, "MOTOR_MAESTRO", motor)
    return motor


ACIERTO = """
    import json
    print(json.dumps({"meta": {"capa": "lexica"}, "pasaje": "El servidor corre en Madrid.",
                      "top": {"id": "n1", "title": "Infra", "section": "Servidor", "file": "notas/infra.md",
                              "score": 1.0}}))
"""
ABSTENCION = """
    import json
    print(json.dumps({"meta": {"abstencion": True}, "resultados": []}))
"""


def _proyectos_mixtos(tmp_path: Path) -> list[dict]:
    return [
        _proyecto_con_mem_falso(tmp_path, "abstiene", ABSTENCION),
        _proyecto_con_mem_falso(tmp_path, "ilegible", "print('esto no es json')\n"),
        _proyecto_con_mem_falso(tmp_path, "lento", "import time\ntime.sleep(10)\n"),
        _proyecto_con_mem_falso(tmp_path, "roto", "import sys\nsys.stderr.write('Traceback: boom')\nsys.exit(2)\n"),
        {"nombre": "borrado", "ruta": str(tmp_path / "no-existe")},
    ]


def test_ask_todos_distingue_abstencion_de_proyecto_fallido(tmp_path, motor_falso):
    entradas = [_proyecto_con_mem_falso(tmp_path, "sabe", ACIERTO), *_proyectos_mixtos(tmp_path)]
    cobertura: dict = {}
    hits = federacion.buscar_en_todos("donde corre el servidor", proyectos=entradas, timeout_s=2, cobertura=cobertura)
    assert [h["proyecto"] for h in hits] == ["sabe"]
    assert cobertura["consultados"] == 2  # "sabe" y "abstiene" contestaron
    motivos = {f["proyecto"]: f["motivo"] for f in cobertura["fallidos"]}
    assert set(motivos) == {"ilegible", "lento", "roto", "borrado"}
    assert "JSON ilegible" in motivos["ilegible"]
    assert "sin respuesta" in motivos["lento"]
    # Solo el codigo de salida: el stderr del proyecto puede llevar texto privado.
    assert "codigo 2" in motivos["roto"] and "boom" not in motivos["roto"]
    assert "carpeta no encontrada" in motivos["borrado"]
    # Sin pedir cobertura la API sigue devolviendo solo la lista (evaluar.py y la skill la usan asi).
    assert federacion.buscar_en_todos("donde corre el servidor", proyectos=entradas[:2], timeout_s=2)[0]["proyecto"] == "sabe"


def test_cli_ask_todos_avisa_de_cobertura_parcial(tmp_path, monkeypatch, capsys, motor_falso):
    entradas = _proyectos_mixtos(tmp_path)
    monkeypatch.setattr(registro, "cargar_proyectos", lambda: entradas)
    args = argparse.Namespace(consulta="donde corre el servidor", limit=5, proyecto="", semantico=False,
                              timeout=2.0, json=False)
    certeza.cmd_ask_todos(args)
    out = capsys.readouterr().out
    assert "Sin resultados en los proyectos que respondieron" in out
    assert "Cobertura parcial: 4 proyecto(s)" in out and "- lento: sin respuesta" in out

    args.json = True
    certeza.cmd_ask_todos(args)
    data = json.loads(capsys.readouterr().out)
    assert data["cobertura"]["parcial"] is True and data["cobertura"]["consultados"] == 1
    assert len(data["cobertura"]["fallidos"]) == 4


def test_cli_ask_todos_sin_fallos_no_avisa(tmp_path, monkeypatch, capsys, motor_falso):
    entradas = [_proyecto_con_mem_falso(tmp_path, "abstiene", ABSTENCION)]
    monkeypatch.setattr(registro, "cargar_proyectos", lambda: entradas)
    certeza.cmd_ask_todos(argparse.Namespace(consulta="nada", limit=5, proyecto="", semantico=False,
                                            timeout=5.0, json=False))
    out = capsys.readouterr().out
    assert "Sin resultados en los proyectos registrados" in out and "Cobertura parcial" not in out


# =====================================================================
# 4. Federacion: el pulso lee el mismo marcador de pendientes que escribe mem.py
# =====================================================================
def test_pulso_usa_el_marcador_real_de_pendientes(tmp_path, motor):
    p = crear_proyecto(tmp_path, "con-nube")
    mem = p / "memoria" / ".mem"
    mem.mkdir(parents=True, exist_ok=True)
    (mem / "nube-sync.json").write_text(json.dumps({"ultimo_ok": "2026-12-01T10:00:00"}), encoding="utf-8")
    entrada = {"nombre": "con-nube", "ruta": str(p)}
    assert federacion.extraer_pulso_proyecto(entrada)["nube"] == "al_dia"

    motor.mark_cloud_pending(p)  # lo que hace mem.py al editar memoria
    assert motor.status_report(p)["nube"]["pendiente_subir"] is True
    assert federacion.extraer_pulso_proyecto(entrada)["nube"] == "pendiente"
    assert "[pendiente]" in federacion.formatear_pulso([federacion.extraer_pulso_proyecto(entrada)])

    # Durante una subida el marcador pasa a ".tomado": sigue sin estar al dia.
    assert ns.take_pending(p)
    assert federacion.extraer_pulso_proyecto(entrada)["nube"] == "pendiente"
    ns.finish_pending(p, success=True)
    assert federacion.extraer_pulso_proyecto(entrada)["nube"] == "al_dia"


# =====================================================================
# 5. Automejora: mismos casos, veto absoluto y bloque propio
# =====================================================================
@pytest.fixture(autouse=True)
def modelo_bloqueado(monkeypatch):
    def prohibido(*args, **kwargs):
        raise AssertionError("llamada no parcheada a llamar_modelo")

    monkeypatch.setattr(am, "llamar_modelo", prohibido)


def _iniciar(tmp: Path, practica: list[str], secretos: list[str], instrucciones: str = "ORIGINAL") -> Path:
    am.cmd_iniciar(argparse.Namespace(carpeta=str(tmp), tipo="general", nombre="", objetivo="", archivo="",
                                      bloqueo="", forzar=False))
    dir_auto = tmp / ".automejora"
    (dir_auto / "instrucciones.md").write_text(instrucciones, encoding="utf-8")
    for e in practica:
        am.guardar_caso(dir_auto, {"entrada": e, "criterios": ["c1"]}, "practica")
    for e in secretos:
        am.guardar_caso(dir_auto, {"entrada": e, "criterios": ["c1"]}, "secreto")
    return dir_auto


def _entrada(prompt: str) -> str:
    return prompt.split("CASO / ENTRADA:\n", 1)[1].split("\n", 1)[0]


def test_comparar_mismos_casos_no_premia_al_candidato_que_rompe_el_juez():
    base = {"nota": 50.0, "por_caso": {"a": 100.0, "b": 0.0, "c": None}}
    cand = {"nota": 100.0, "por_caso": {"a": None, "b": 100.0, "c": 100.0}}
    assert am.comparar_mismos_casos(base, cand) == (50.0, 50.0, 2)
    # Evaluador por comando (sin detalle por caso): notas globales.
    assert am.comparar_mismos_casos({"nota": 40.0, "por_caso": {}}, {"nota": 60.0, "por_caso": {}}) == (40.0, 60.0, 0)


def test_mejora_que_hace_fallar_al_juez_no_se_promociona(tmp_path, monkeypatch):
    """Base: A bien, B mal (50 %). Candidato: B bien pero en A el juez no puede puntuar.
    Antes se quitaba A del denominador (candidato 100 %) y se promocionaba una regresion."""
    dir_auto = _iniciar(tmp_path, ["PRAC-A", "PRAC-B"], ["SECR-A", "SECR-B"])

    def fake(prompt, **kw):
        if "<ARTEFACTO>" in prompt:
            return "<MOTIVO>m</MOTIVO><ARTEFACTO>NUEVO TEXTO</ARTEFACTO>", 0.0
        if "CRITERIOS (SÍ/NO)" in prompt:
            resp = prompt.split("RESPUESTA A EVALUAR:\n", 1)[1].split("\n", 1)[0]
            if resp.startswith("NUEVO") and resp.endswith("-A"):
                return "no es json", 0.0
            cumple = resp.endswith("-A") if resp.startswith("VIEJO") else True
            return json.dumps({"resultados": [{"n": 1, "cumple": cumple}]}), 0.0
        return ("NUEVO-" if "NUEVO TEXTO" in prompt else "VIEJO-") + _entrada(prompt), 0.0

    monkeypatch.setattr(am, "llamar_modelo", fake)
    res = am.ejecutar_mejora(dir_auto / "config.json", vueltas_arg=1)
    assert res["aceptada"] is False
    assert (dir_auto / "instrucciones.md").read_text(encoding="utf-8") == "ORIGINAL"
    vuelta = json.loads((dir_auto / "historial.json").read_text(encoding="utf-8"))[-1]
    assert vuelta["nota_despues"] == 100.0  # la media sesgada habria subido de 50 a 100
    assert vuelta["mismos_casos"] == {"antes": 50.0, "despues": 50.0}


def _modelo_con_firma(monkeypatch):
    """Base: firma siempre, solo A bien (33 %). Candidato: B y C bien (67 %) pero en A olvida la firma."""
    def fake(prompt, **kw):
        if "<ARTEFACTO>" in prompt:
            return "<MOTIVO>m</MOTIVO><ARTEFACTO>NUEVO TEXTO</ARTEFACTO>", 0.0
        if "CRITERIOS (SÍ/NO)" in prompt:
            resp = prompt.split("RESPUESTA A EVALUAR:\n", 1)[1].split("\n", 1)[0]
            cumple = resp.startswith("NUEVO") or resp.endswith("-A FIRMA")
            return json.dumps({"resultados": [{"n": 1, "cumple": cumple}]}), 0.0
        caso = _entrada(prompt)
        if "NUEVO TEXTO" in prompt:
            return f"NUEVO-{caso}" + ("" if caso.endswith("-A") else " FIRMA"), 0.0
        return f"VIEJO-{caso} FIRMA", 0.0

    monkeypatch.setattr(am, "llamar_modelo", fake)


@pytest.mark.parametrize("absoluto", [True, False])
def test_candado_absoluto_veta_aunque_suba_la_media(tmp_path, monkeypatch, absoluto):
    dir_auto = _iniciar(tmp_path, ["PRAC-A", "PRAC-B", "PRAC-C"], ["SECR-A", "SECR-B", "SECR-C"])
    cand = json.loads((dir_auto / "candados.json").read_text(encoding="utf-8"))
    cand["obligatorias"] = ["FIRMA"]
    cand["absoluto"] = absoluto
    (dir_auto / "candados.json").write_text(json.dumps(cand), encoding="utf-8")
    _modelo_con_firma(monkeypatch)
    res = am.ejecutar_mejora(dir_auto / "config.json", vueltas_arg=1)
    texto = (dir_auto / "instrucciones.md").read_text(encoding="utf-8")
    if absoluto:
        assert res["aceptada"] is False and texto == "ORIGINAL"
        vuelta = json.loads((dir_auto / "historial.json").read_text(encoding="utf-8"))[-1]
        assert vuelta["veto_absoluto"] == ["[caso-01] VETO ABSOLUTO por candados: Falta término obligatorio: 'FIRMA'"]
    else:  # control: sin "absoluto" la media manda (veto solo por caso, como antes)
        assert res["aceptada"] is True and texto == "NUEVO TEXTO"


def test_comando_candado_absoluto_lo_declara(tmp_path):
    _iniciar(tmp_path, ["PRAC-A"], [])
    am.cmd_candado(argparse.Namespace(carpeta=str(tmp_path), prohibir=[], obligar=["FIRMA"], patron_prohibido=[],
                                      patron_obligatorio=[], max_palabras=None, min_palabras=None, absoluto=True))
    data = json.loads((tmp_path / ".automejora" / "candados.json").read_text(encoding="utf-8"))
    assert data["absoluto"] is True and "FIRMA" in data["obligatorias"]


def _modelo_bloque(monkeypatch, artefacto: Path, vistos: list, editar_fuera: str = "", editar_dentro: bool = False):
    def fake(prompt, **kw):
        if "<ARTEFACTO>" in prompt:
            vistos.append(prompt)
            t = artefacto.read_text(encoding="utf-8")
            if editar_fuera:
                artefacto.write_text(t.replace("PIE", editar_fuera), encoding="utf-8")
            if editar_dentro:
                artefacto.write_text(t.replace("ORIGINAL", "ORIGINAL retocado"), encoding="utf-8")
            return "<MOTIVO>m</MOTIVO><ARTEFACTO>NUEVO TEXTO</ARTEFACTO>", 0.0
        if "CRITERIOS (SÍ/NO)" in prompt:
            cumple = "BUENA" in prompt
            return json.dumps({"resultados": [{"n": 1, "cumple": cumple}]}), 0.0
        return ("BUENA" if "NUEVO TEXTO" in prompt else "MALA"), 0.0

    monkeypatch.setattr(am, "llamar_modelo", fake)


BLOQUE = f"CABECERA\n{am.MARCA_INICIO}\nORIGINAL\n{am.MARCA_FIN}\nPIE\n"


def test_automejora_solo_escribe_su_bloque(tmp_path, monkeypatch):
    dir_auto = _iniciar(tmp_path, ["PRAC"], ["SECR"], instrucciones=BLOQUE)
    artefacto = dir_auto / "instrucciones.md"
    vistos: list = []
    _modelo_bloque(monkeypatch, artefacto, vistos, editar_fuera="PIE editado por el usuario")
    res = am.ejecutar_mejora(dir_auto / "config.json", vueltas_arg=1)
    assert res["aceptada"] is True
    assert artefacto.read_text(encoding="utf-8") == (
        f"CABECERA\n{am.MARCA_INICIO}\nNUEVO TEXTO\n{am.MARCA_FIN}\nPIE editado por el usuario\n")
    assert vistos and "CABECERA" not in vistos[0]  # el editor solo ve el bloque


def test_automejora_no_escribe_si_cambia_su_bloque(tmp_path, monkeypatch):
    dir_auto = _iniciar(tmp_path, ["PRAC"], ["SECR"], instrucciones=BLOQUE)
    artefacto = dir_auto / "instrucciones.md"
    _modelo_bloque(monkeypatch, artefacto, [], editar_dentro=True)
    res = am.ejecutar_mejora(dir_auto / "config.json", vueltas_arg=1)
    assert res["aceptada"] is False
    assert "ORIGINAL retocado" in artefacto.read_text(encoding="utf-8")


def test_marcas_mal_puestas_no_se_adivinan():
    assert am.partir_bloque("sin marcas") is None
    for malo in (f"{am.MARCA_INICIO} x", f"{am.MARCA_FIN} x {am.MARCA_INICIO}",
                 f"{am.MARCA_INICIO}{am.MARCA_INICIO}{am.MARCA_FIN}"):
        with pytest.raises(ValueError):
            am.partir_bloque(malo)


# =====================================================================
# 6. propagar --con-reglas: un error en reglas globales sale en el codigo de salida
# =====================================================================
def _destinos_reglas(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    ok, bloqueado = tmp_path / "ok" / "CLAUDE.md", tmp_path / "bloqueado" / "AGENTS.md"
    for p in (ok, bloqueado):
        p.parent.mkdir(parents=True)
        p.write_text("# Reglas propias\n", encoding="utf-8")
    monkeypatch.setattr(certeza, "destinos_reglas_globales", lambda: [("Bloqueado", bloqueado), ("Ok", ok)])
    escribir = certeza._escribir

    def falla_en_bloqueado(path, texto):
        if Path(path) == bloqueado:
            raise PermissionError("archivo abierto en otro programa")
        escribir(path, texto)

    monkeypatch.setattr(certeza, "_escribir", falla_en_bloqueado)
    return ok, bloqueado


def test_propagar_con_reglas_falla_si_una_regla_no_se_escribe(tmp_path, monkeypatch, capsys):
    ok, bloqueado = _destinos_reglas(tmp_path, monkeypatch)
    args = argparse.Namespace(proyecto=None, dry_run=False, sin_hooks=False, con_skills=False, con_reglas=True)
    with pytest.raises(SystemExit) as exc:
        certeza.cmd_propagar(args)
    assert exc.value.code == 1
    assert "ERROR Bloqueado" in capsys.readouterr().out
    assert certeza.REGLAS_INICIO in ok.read_text(encoding="utf-8")  # el resto se sigue actualizando
    assert certeza.REGLAS_INICIO not in bloqueado.read_text(encoding="utf-8")

    with pytest.raises(SystemExit) as exc2:
        certeza.cmd_propagar_reglas(argparse.Namespace(dry_run=False))
    assert exc2.value.code == 1


def test_propagar_con_reglas_sin_errores_sale_con_cero(tmp_path, monkeypatch):
    ok, bloqueado = _destinos_reglas(tmp_path, monkeypatch)
    monkeypatch.setattr(certeza, "destinos_reglas_globales", lambda: [("Ok", ok)])
    with pytest.raises(SystemExit) as exc:
        certeza.cmd_propagar(argparse.Namespace(proyecto=None, dry_run=False, sin_hooks=False, con_skills=False,
                                               con_reglas=True))
    assert exc.value.code == 0
