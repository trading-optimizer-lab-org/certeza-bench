"""F43: cuarentena y abstencion en la busqueda y en el pasaje de `ask`.

Lo que esta en cuarentena (`confianza: cuarentena` en notas o decisiones, columna `confianza` del indice v6) nunca sale
FIRME: ni por el camino de codigo, ni por evidencia exacta, linea vigente, entidad nombrada o nota del reranker. Sale
como [VERIFICA] con el motivo y la orden para confirmarlo. Al confirmarlo (`mem.py confirm`) contesta como siempre.
Con todo verificado, la salida es identica byte a byte (las fotos de tests/test_golden_salida.py no cambian)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from conftest import nota

VERIFICADA = "## Factura\nLa factura FAC-2041 del proveedor Hetzner asciende a 340 euros.\n"
DUDOSA = "## Factura\nLa factura FAC-7788 del proveedor Hetzner asciende a 999 euros.\n"


def _mem(root, *args):
    return subprocess.run([sys.executable, str(root / "memoria" / "mem.py"), *args], capture_output=True, text=True,
                          encoding="utf-8", cwd=root, env=dict(os.environ))


def _corpus(motor, root, confianza_dudosa: str = "cuarentena"):
    nota(root, "hetzner.md", VERIFICADA)
    meta = {"confianza": confianza_dudosa, "agente": "bot"} if confianza_dudosa else {}
    nota(root, "rumor.md", DUDOSA, **meta)
    motor.build_index(root)


def _sin_firme_en_cuarentena(out: dict) -> None:
    assert out["banda"] == "VERIFICA" and out["texto"].startswith("[VERIFICA] ")
    assert "CUARENTENA: en cuarentena" in out["texto"] and "mem.py confirm" in out["texto"]


# ---------------------------------------------------------------------
# Nunca FIRME: camino de codigo, entidad nombrada y vias simuladas
# ---------------------------------------------------------------------
def test_codigo_exacto_en_cuarentena_sale_verifica_con_motivo(proyecto, motor):
    _corpus(motor, proyecto)
    control = motor.ask(proyecto, "importe de la factura FAC-2041")
    assert control["banda"] == "FIRME" and "CUARENTENA" not in control["texto"]
    out = motor.ask(proyecto, "importe de la factura FAC-7788")
    assert out["top"]["file"].endswith("rumor.md")
    _sin_firme_en_cuarentena(out)
    assert "mem.py confirm memoria/notas/rumor.md" in out["texto"]
    assert out["meta"]["cuarentena"] == out["top"]["id"]


def test_decision_en_cuarentena_sale_verifica_y_al_confirmar_firme(proyecto, motor):
    rec = motor.add_decision(proyecto, "Replica", "La replica usa el servidor DB-4471", confianza="cuarentena")
    out = motor.ask(proyecto, "servidor DB-4471")
    assert out["top"]["id"] == rec["id"]
    _sin_firme_en_cuarentena(out)
    assert f"mem.py confirm {rec['id']}" in out["texto"]
    motor.procedencia_confirmar_decision(proyecto, rec["id"], autor="Revisora")
    despues = motor.ask(proyecto, "servidor DB-4471")
    assert despues["banda"] == "FIRME" and "CUARENTENA" not in despues["texto"]
    assert "cuarentena" not in despues["meta"]


@pytest.mark.parametrize("confianza,banda", [("verificada", "FIRME"), ("cuarentena", "VERIFICA")])
def test_entidad_nombrada_en_cuarentena_no_da_firme(proyecto, motor, confianza, banda):
    nota(proyecto, "flota.md", "## Flota\nLa furgoneta de Popescu es una Kangoo blanca.\n", confianza=confianza)
    nota(proyecto, "equipo.md", "## Equipo\nPopescu lleva el reparto de la zona norte.\n")
    motor.build_index(proyecto)
    out = motor.ask(proyecto, "furgoneta de Popescu")
    assert out["top"]["file"].endswith("flota.md") and out["banda"] == banda
    assert ("CUARENTENA" in out["texto"]) == (confianza == "cuarentena")


@pytest.mark.parametrize("via", ["vigente", "exacto", "semantica", "codigo"])
def test_ninguna_via_saca_firme_lo_que_esta_en_cuarentena(proyecto, motor, monkeypatch, via):
    """Simula cada via que da FIRME (linea vigente, evidencia exacta, nota alta del reranker, camino de codigo): el
    candado es el mismo para todas. El control verificado, con la misma simulacion, sale FIRME."""
    _corpus(motor, proyecto)
    original = motor.search_ctx

    def forzada(ctx, query, *a, **k):
        res = original(ctx, query, *a, **k)
        for c in res["cands"]:
            c["firme"] = True
            if via == "semantica":
                c["score_sem"] = 9.0
            elif via == "codigo":
                res["meta"]["ruta"] = "codigo"
            else:
                c[via] = True
        return res

    monkeypatch.setattr(motor, "search_ctx", forzada)
    assert motor.ask(proyecto, "factura del proveedor Hetzner FAC-2041")["banda"] == "FIRME"
    out = motor.ask(proyecto, "factura del proveedor Hetzner FAC-7788")
    assert out["top"]["file"].endswith("rumor.md")
    _sin_firme_en_cuarentena(out)


# ---------------------------------------------------------------------
# Un verificado firme no lo suplanta uno en cuarentena
# ---------------------------------------------------------------------
def test_cuarentena_no_suplanta_al_verificado_firme(proyecto, motor):
    dudosa = "## Factura FAC-5000\nImporte de la factura FAC-5000: 999 euros. Factura FAC-5000 de Hetzner.\n"
    buena = "## Pagos\nEl importe de la factura FAC-5000 que pagamos fue de 340 euros en total.\n"
    nota(proyecto, "rumor.md", dudosa)
    nota(proyecto, "pagos.md", buena)
    motor.build_index(proyecto)
    antes = motor.ask(proyecto, "importe de la factura FAC-5000")
    assert antes["top"]["file"].endswith("rumor.md") and antes["banda"] == "FIRME", "precondicion: gana la dudosa"
    nota(proyecto, "rumor.md", dudosa, confianza="cuarentena")
    motor.build_index(proyecto)
    out = motor.ask(proyecto, "importe de la factura FAC-5000")
    assert out["top"]["file"].endswith("pagos.md") and out["banda"] == "FIRME"
    assert "999" not in out["pasaje"]


def test_orden_sin_suplantar_unitario(motor):
    ctx = SimpleNamespace(cuarentena=frozenset({"q1", "q2"}))
    fila = lambda i, firme: {"id": i, "firme": firme}  # noqa: E731
    rows = [fila("q1", True), fila("v0", False), fila("q2", True), fila("v1", True), fila("v2", True)]
    assert [c["id"] for c in motor._cuarentena_sin_suplantar(ctx, rows)] == ["v0", "v1", "q1", "q2", "v2"]
    sin_firme = [fila("q1", True), fila("v0", False)]
    assert motor._cuarentena_sin_suplantar(ctx, sin_firme) is sin_firme, "sin verificado firme no se reordena"
    primero = [fila("v1", True), fila("q1", True)]
    assert motor._cuarentena_sin_suplantar(ctx, primero) is primero


# ---------------------------------------------------------------------
# Premisa, search y consola
# ---------------------------------------------------------------------
@pytest.mark.parametrize("confianza", ["verificada", "cuarentena"])
def test_premisa_registrada_en_cuarentena_no_desmiente(proyecto, motor, confianza):
    nota(proyecto, "premisas.md", "## Oficina de Lyon\nPremisa falsa: cuando abrio la oficina de Lyon\n"
                                  "Corrección: no hay oficina en Lyon; la sede esta en Valencia.\n", confianza=confianza)
    motor.build_index(proyecto)
    out = motor.ask(proyecto, "cuando abrio la oficina de Lyon")
    if confianza == "verificada":
        assert out["texto"].startswith("[PREMISA DESMENTIDA]")
    else:
        assert not out["texto"].startswith("[PREMISA DESMENTIDA]") and out["banda"] != "FIRME"


def test_search_marca_la_cuarentena(proyecto, motor):
    _corpus(motor, proyecto)
    res = {r["file"].rsplit("/", 1)[-1]: r for r in motor.search_docs(proyecto, "factura Hetzner")}
    assert res["rumor.md"]["cuarentena"] is True and res["rumor.md"]["snippet"].startswith("[CUARENTENA:")
    assert "cuarentena" not in res["hetzner.md"] and not res["hetzner.md"]["snippet"].startswith("[CUARENTENA")
    salida = _mem(proyecto, "search", "factura Hetzner")
    assert salida.returncode == 0 and "[CUARENTENA:" in salida.stdout


def test_confirmar_por_consola_devuelve_la_respuesta_firme(proyecto, motor):
    _corpus(motor, proyecto)
    antes = _mem(proyecto, "ask", "importe de la factura FAC-7788")
    assert antes.returncode == 0 and antes.stdout.startswith("[VERIFICA] ") and "CUARENTENA" in antes.stdout
    conf = _mem(proyecto, "confirm", "rumor.md", "--autor", "Revisora")
    assert conf.returncode == 0, conf.stderr
    despues = _mem(proyecto, "ask", "importe de la factura FAC-7788")
    assert despues.returncode == 0 and not despues.stdout.startswith("[VERIFICA]")
    assert "CUARENTENA" not in despues.stdout and "999" in despues.stdout


def test_cache_del_mcp_no_guarda_la_cuarentena_tras_confirmar(proyecto, motor):
    _corpus(motor, proyecto)
    with motor.Ctx(proyecto) as ctx:
        assert motor.ask_ctx(ctx, "importe de la factura FAC-7788", cache=True)["banda"] == "VERIFICA"
        motor.confirm_note(proyecto, "rumor.md", autor="Revisora")
        # El mismo contexto (proceso largo, como el MCP) ve la confirmacion: cambia la generacion del indice.
        assert motor.ask_ctx(ctx, "importe de la factura FAC-7788", cache=True)["banda"] == "FIRME"
        assert ctx.cuarentena == frozenset()
    with motor.Ctx(proyecto) as ctx:
        assert motor.ask_ctx(ctx, "importe de la factura FAC-7788", cache=True)["banda"] == "FIRME"


# ---------------------------------------------------------------------
# Cero impacto con todo verificado
# ---------------------------------------------------------------------
CONSULTAS = ["importe de la factura FAC-2041", "importe de la factura FAC-7788", "factura Hetzner",
             "furgoneta de Popescu", "cuanto cuesta", "proveedor"]


def _salidas(motor, root) -> str:
    asks = [motor.ask(root, q) for q in CONSULTAS]
    searches = [motor.search_docs(root, q) for q in CONSULTAS]
    return json.dumps({"ask": asks, "search": searches}, ensure_ascii=False, sort_keys=True, default=str)


@pytest.mark.parametrize("explicita", ["", "verificada"])
def test_todo_verificado_sale_identico_y_no_toca_la_cuarentena(tmp_path, motor, monkeypatch, explicita):
    """Registros sin `confianza` (antiguos) o con `confianza: verificada`: misma salida byte a byte y el codigo de
    cuarentena no se ejecuta (ni reordena ni marca)."""
    from conftest import crear_proyecto

    base = crear_proyecto(tmp_path / "a")
    _corpus(motor, base, confianza_dudosa="")
    nota(base, "flota.md", "## Flota\nLa furgoneta de Popescu es una Kangoo blanca.\n")
    motor.add_decision(base, "Replica", "La replica usa el servidor DB-4471")
    otro = crear_proyecto(tmp_path / "b")
    _corpus(motor, otro, confianza_dudosa=explicita)
    nota(otro, "flota.md", "## Flota\nLa furgoneta de Popescu es una Kangoo blanca.\n")
    motor.add_decision(otro, "Replica", "La replica usa el servidor DB-4471",
                       **({"confianza": explicita} if explicita else {}))
    ref = _salidas(motor, base)
    monkeypatch.setattr(motor, "_cuarentena_sin_suplantar", lambda *a: pytest.fail("no debe reordenar"))
    monkeypatch.setattr(motor, "motivo_cuarentena", lambda *a: pytest.fail("no debe marcar"))
    with motor.Ctx(otro) as ctx:
        assert ctx.cuarentena == frozenset()
    assert _salidas(motor, otro).replace(str(otro), str(base)) == ref
    assert "CUARENTENA" not in ref and '"cuarentena"' not in ref
