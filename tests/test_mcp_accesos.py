"""F31: registro de accesos del servidor MCP en memoria/.mem/accesos.jsonl, sin texto de consultas ni respuestas."""
from __future__ import annotations

import collections
import json
import subprocess
import sys
import threading
from pathlib import Path

from test_mcp import MODERNO, lanzar, proyecto_principal

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import mcp_accesos  # noqa: E402

CANARIO = "CANARIO_SECRETO_987654"
CAMPOS = ["ts", "herramienta", "cliente", "cliente_fiable", "resultado", "huella", "ms"]
HILOS, PROCESOS, POR_ESCRITOR = 20, 20, 5
HIJO = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import mcp_accesos
arranque = Path(sys.argv[3])
while not arranque.exists():
    time.sleep(0.002)
ok = [mcp_accesos.registrar(sys.argv[2], mcp_accesos.entrada("ask", "proc", "ok", {"q": f"p{sys.argv[4]}-{k}"}, 1.0))
      for k in range(int(sys.argv[5]))]
sys.exit(0 if all(ok) else 1)
"""


def _lineas(root: Path) -> list[dict]:
    datos = mcp_accesos.ruta(root).read_bytes()
    assert datos.endswith(b"\n")
    return [json.loads(x) for x in datos.decode("utf-8").split("\n")[:-1]]


def test_sanear_cliente_quita_control_formato_y_acota():
    assert mcp_accesos.sanear_cliente({"name": "Claude Code", "version": "2.1"}) == "Claude Code/2.1"
    sucio = mcp_accesos.sanear_cliente({"name": "a\x1b[31m‮b​\nc\x00" + "z" * 500, "version": 7})
    assert sucio.startswith("a [31m b c") and len(sucio) == mcp_accesos.CLIENTE_MAX
    assert not any(ord(c) < 32 or c in "‮​" for c in sucio)
    for basura in (None, "texto", ["x"], {"name": 3}, {}):
        assert mcp_accesos.sanear_cliente(basura) == ""
    assert mcp_accesos.codigo_resultado("ROOT_REQUIRED: arranca...", True) == "ROOT_REQUIRED"
    assert mcp_accesos.codigo_resultado(f"{CANARIO} sin dos puntos", True) == "ERROR"
    assert mcp_accesos.codigo_resultado(CANARIO, False) == "ok"


def test_registro_guarda_huella_y_nunca_el_texto(tmp_path):
    root = proyecto_principal(tmp_path)
    args = {"q": f"¿Dónde está {CANARIO}?", "alt": [CANARIO.lower()]}
    assert mcp_accesos.registrar(root, mcp_accesos.entrada("ask", "pruebas/1", "ok", args, 12.34))
    datos = mcp_accesos.ruta(root).read_bytes()
    assert CANARIO.encode() not in datos and CANARIO.lower().encode() not in datos
    (reg,) = _lineas(root)
    assert list(reg) == CAMPOS
    assert reg["huella"] == mcp_accesos.huella(args) and len(reg["huella"]) == 16
    assert reg["huella"] != mcp_accesos.huella({"q": "otra"})
    assert reg["cliente_fiable"] is False and reg["resultado"] == "ok" and reg["ms"] == 12.3
    assert reg["ts"].endswith("Z") and reg["ts"][4] == "-" and reg["ts"][10] == "T"
    # Sin memoria/ o con el archivo sustituido por una carpeta: no escribe y no lanza.
    assert not mcp_accesos.registrar(tmp_path / "nada", mcp_accesos.entrada("ask", "", "ok", {}, 0))
    otro = proyecto_principal(tmp_path / "b")
    mcp_accesos.ruta(otro).mkdir(parents=True)
    assert not mcp_accesos.registrar(otro, mcp_accesos.entrada("ask", "", "ok", {}, 0))


def test_hilos_y_procesos_a_la_vez_dan_una_linea_json_valida_por_llamada(tmp_path):
    root = proyecto_principal(tmp_path)
    arranque = tmp_path / "arranque"
    hijos = [subprocess.Popen([sys.executable, "-I", "-c", HIJO, str(RAIZ), str(root), str(arranque), str(i),
                               str(POR_ESCRITOR)]) for i in range(PROCESOS)]
    barrera = threading.Barrier(HILOS + 1)
    fallos = []

    def hilo(i: int) -> None:
        barrera.wait()
        for k in range(POR_ESCRITOR):
            reg = mcp_accesos.entrada("expand", "hilo", "ok", {"id": f"h{i}-{k}", "q": CANARIO}, 0.5)
            if not mcp_accesos.registrar(root, reg):
                fallos.append(i)

    hilos = [threading.Thread(target=hilo, args=(i,)) for i in range(HILOS)]
    for h in hilos:
        h.start()
    arranque.write_text("ya")
    barrera.wait()
    for h in hilos:
        h.join()
    assert [p.wait(60) for p in hijos] == [0] * PROCESOS and not fallos
    lineas = _lineas(root)
    total = (HILOS + PROCESOS) * POR_ESCRITOR
    assert len(lineas) == total and all(list(r) == CAMPOS for r in lineas)
    assert len({r["huella"] for r in lineas}) == total
    assert collections.Counter(r["cliente"] for r in lineas) == {"hilo": HILOS * POR_ESCRITOR,
                                                                 "proc": PROCESOS * POR_ESCRITOR}
    assert CANARIO.encode() not in mcp_accesos.ruta(root).read_bytes()


def test_servidor_real_anota_cada_llamada_sin_texto_y_las_escrituras_en_cuarentena(tmp_path):
    root = proyecto_principal(tmp_path)
    c = lanzar("--carpeta", str(root), "--write")
    info = {"name": "Agente\x07 ‮demo\n" + "x" * 200, "version": "1.0"}
    c.pedir(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": info})
    c.enviar({"jsonrpc": "2.0", "method": "notifications/initialized"})
    cliente = mcp_accesos.sanear_cliente(info)
    assert cliente.startswith("Agente demo x") and len(cliente) == 64

    ask = {"q": f"proveedor de transporte {CANARIO}"}
    texto, err = c.tool(2, "ask", ask)
    assert not err and CANARIO not in texto
    texto, err = c.tool(3, "ask", {"q": "proveedor de transporte", "recibo": True})
    assert not err and "\n[RECIBO] memoria/notas/proveedores.md:L" in texto
    texto, err = c.tool(4, "decide", {"titulo": f"Clave {CANARIO}", "decision": "Usar el banco Pinar",
                                      "motivo": "menos comisiones", "clave": "op-1"})
    assert not err and texto.endswith("en cuarentena.")
    assert c.tool(5, "ask", {"q": CANARIO, "sobra": 1})[1]  # INVALID_ARGUMENT
    assert c.pedir(6, "tools/call", {"name": CANARIO, "arguments": {}})["error"]["code"] == -32602
    assert "contents" in c.pedir(7, "resources/read", {"uri": "certeza://project/estado"})["result"]
    meta = dict(MODERNO, **{"io.modelcontextprotocol/clientInfo": {"name": "moderno", "version": "2"}})
    assert c.tool(8, "expand", {"id": "not-000000000000", "q": CANARIO}, meta)[1]
    assert c.pedir(9, "tools/list")["result"]["tools"]  # el catalogo no es un acceso a datos: no se anota
    assert c.cerrar() == 0

    lineas = _lineas(root)
    assert len(lineas) == 7 and all(list(r) == CAMPOS and r["cliente_fiable"] is False for r in lineas)
    assert collections.Counter((r["herramienta"], r["resultado"], r["cliente"]) for r in lineas) == {
        ("ask", "ok", cliente): 2, ("decide", "ok", cliente): 1, ("ask", "INVALID_ARGUMENT", cliente): 1,
        ("desconocida", "RPC-32602", cliente): 1, ("resources/read", "ok", cliente): 1,
        ("expand", "NOT_FOUND", "moderno/2"): 1}
    assert mcp_accesos.huella(ask) in {r["huella"] for r in lineas}
    # El canario no sale en el registro, ni en ningun otro archivo de .mem, ni en el diagnostico del servidor.
    for p in (root / "memoria" / ".mem").rglob("*"):
        assert not p.is_file() or CANARIO.encode() not in p.read_bytes(), p
    assert CANARIO.encode() not in bytes(c.err)
    # La escritura por MCP lleva procedencia mcp, el mismo cliente saneado y entra en cuarentena.
    rec = json.loads((root / "memoria" / "decisiones.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rec["confianza"] == "cuarentena"
    assert rec["procedencia"] == {"autor": "", "agente": cliente, "modelo": "", "canal": "mcp"}
