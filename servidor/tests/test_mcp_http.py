"""POST /mcp sin estado: 2026-07-28 (cabeceras Mcp-Method y Mcp-Name) y 2025-11-25 (sin sesion)."""
from __future__ import annotations

import base64

from conftest import auth, nota

MODERNA = "2026-07-28"
META = {"io.modelcontextprotocol/protocolVersion": MODERNA,
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "prueba", "version": "1"}}


def _moderna(cli, clave, metodo, params=None, rid=1, cab=None, nombre=None):
    params = dict(params or {}, _meta=META)
    h = {**auth(clave), "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": MODERNA,
         "Mcp-Method": metodo}
    if nombre is not None:
        h["Mcp-Name"] = nombre
    h.update(cab or {})
    return cli.post("/mcp", json={"jsonrpc": "2.0", "id": rid, "method": metodo, "params": params}, headers=h)


def _clasica(cli, clave, metodo, params=None, rid=1, version="2025-11-25"):
    h = {**auth(clave), "Accept": "application/json, text/event-stream"}
    if version:
        h["MCP-Protocol-Version"] = version
    cuerpo = {"jsonrpc": "2.0", "method": metodo, "params": params or {}}
    if rid is not None:
        cuerpo["id"] = rid
    return cli.post("/mcp", json=cuerpo, headers=h)


def _preparar(cli, k):
    r = cli.put("/v1/notas/notas/proveedor.md", content=nota("proveedor", "El proveedor de fibra es Zarzaluz."),
                headers=auth(k["a_escritura"]))
    assert r.status_code == 200


def test_moderna_discover_list_y_call(servidor):
    cli, _, esp, k = servidor
    _preparar(cli, k)
    r = _moderna(cli, k["a_escritura"], "server/discover")
    assert r.status_code == 200 and MODERNA in r.json()["result"]["supportedVersions"]
    assert "mcp-session-id" not in {h.lower() for h in r.headers}
    r = _moderna(cli, k["a_escritura"], "tools/list")
    res = r.json()["result"]
    assert [t["name"] for t in res["tools"]] == ["ask", "expand", "decide"]
    assert res["resultType"] == "complete" and res["_meta"]["io.modelcontextprotocol/serverInfo"]["name"]
    r = _moderna(cli, k["a_escritura"], "tools/call", {"name": "ask", "arguments": {"q": "proveedor de fibra"}},
                 nombre="ask")
    texto = r.json()["result"]["content"][0]["text"]
    assert r.status_code == 200 and "Zarzaluz" in texto and not r.json()["result"].get("isError")
    r = _moderna(cli, k["a_escritura"], "tools/call",
                 {"name": "decide", "arguments": {"titulo": "Fibra", "decision": "Seguir", "motivo": "precio",
                                                  "clave": "k-1"}}, nombre="decide")
    assert r.json()["result"]["content"][0]["text"].startswith("Guardada [dec-")


def test_moderna_lectura_no_ve_decide(servidor):
    cli, _, esp, k = servidor
    r = _moderna(cli, k["a_lectura"], "tools/list")
    assert [t["name"] for t in r.json()["result"]["tools"]] == ["ask", "expand"]
    r = _moderna(cli, k["a_lectura"], "tools/call",
                 {"name": "decide", "arguments": {"titulo": "t", "decision": "d", "motivo": "m", "clave": "c"}},
                 nombre="decide")
    assert r.json()["error"]["code"] == -32602


def test_moderna_cabeceras_que_no_coinciden_dan_400_header_mismatch(servidor):
    cli, _, esp, k = servidor
    c = k["a_lectura"]
    r = _moderna(cli, c, "tools/call", {"name": "ask", "arguments": {"q": "x"}}, nombre="expand")
    assert r.status_code == 400 and r.json()["error"]["code"] == -32020
    r = _moderna(cli, c, "tools/call", {"name": "ask", "arguments": {"q": "x"}})  # sin Mcp-Name
    assert r.status_code == 400 and r.json()["error"]["code"] == -32020
    r = _moderna(cli, c, "tools/list", cab={"Mcp-Method": "tools/call"})
    assert r.status_code == 400 and r.json()["error"]["code"] == -32020
    r = _moderna(cli, c, "tools/list", cab={"MCP-Protocol-Version": "2025-11-25"})
    assert r.status_code == 400 and r.json()["error"]["code"] == -32020
    b64 = "=?base64?" + base64.b64encode("ask".encode()).decode() + "?="
    r = _moderna(cli, c, "tools/call", {"name": "ask", "arguments": {"q": "x"}}, nombre=b64)
    assert r.status_code == 200, "Mcp-Name en base64 se decodifica antes de comparar"


def test_moderna_version_no_soportada_y_metodo_desconocido(servidor):
    cli, _, esp, k = servidor
    meta = dict(META, **{"io.modelcontextprotocol/protocolVersion": "2099-01-01"})
    r = cli.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": meta}},
                 headers={**auth(k["a_lectura"]), "MCP-Protocol-Version": "2099-01-01", "Mcp-Method": "tools/list"})
    assert r.status_code == 400 and r.json()["error"]["code"] == -32022
    assert MODERNA in r.json()["error"]["data"]["supported"]
    r = _moderna(cli, k["a_lectura"], "prompts/list")
    assert r.status_code == 404 and r.json()["error"]["code"] == -32601


def test_clasica_2025_11_25_sin_sesion(servidor):
    cli, _, esp, k = servidor
    _preparar(cli, k)
    c = k["a_lectura"]
    r = _clasica(cli, c, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                        "clientInfo": {"name": "x", "version": "1"}}, version=None)
    assert r.status_code == 200 and r.json()["result"]["protocolVersion"] == "2025-11-25"
    assert "mcp-session-id" not in {h.lower() for h in r.headers}
    assert _clasica(cli, c, "notifications/initialized", rid=None).status_code == 202
    # Sin estado: otra peticion suelta funciona aunque no haya sesion.
    r = _clasica(cli, c, "tools/call", {"name": "ask", "arguments": {"q": "proveedor de fibra"}})
    assert r.status_code == 200 and "Zarzaluz" in r.json()["result"]["content"][0]["text"]
    assert "resultType" not in r.json()["result"]
    r = _clasica(cli, c, "tools/list", version="2024-11-05")
    assert "annotations" not in r.json()["result"]["tools"][0]
    r = _clasica(cli, c, "tools/list", version="1999-01-01")
    assert r.status_code == 400


def test_mcp_transporte_get_401_y_origin(servidor):
    cli, _, esp, k = servidor
    assert cli.get("/mcp", headers=auth(k["a_lectura"])).status_code == 405
    assert cli.delete("/mcp", headers=auth(k["a_lectura"])).status_code == 405
    r = _moderna(cli, "cz_000000000000_mal", "tools/list")
    assert r.status_code == 401 and "bearer" in r.headers["www-authenticate"].lower()
    r = _moderna(cli, k["a_lectura"], "tools/list", cab={"Origin": "https://evil.test"})
    assert r.status_code == 403
    r = cli.post("/mcp", content=b"{roto", headers=auth(k["a_lectura"]))
    assert r.status_code == 400 and r.json()["error"]["code"] == -32700


def test_mcp_argumentos_invalidos_y_cuota(servidor):
    cli, control, esp, k = servidor
    r = _moderna(cli, k["a_lectura"], "tools/call", {"name": "ask", "arguments": {"q": ""}}, nombre="ask")
    assert r.json()["result"]["isError"] and "INVALID_ARGUMENT" in r.json()["result"]["content"][0]["text"]
    conn = control._conn()
    conn.execute("UPDATE espacios SET pares_minuto = 15 WHERE id = ?", (esp["a"],))
    conn.close()
    _moderna(cli, k["a_lectura"], "tools/call", {"name": "ask", "arguments": {"q": "uno"}}, nombre="ask")
    r = _moderna(cli, k["a_lectura"], "tools/call", {"name": "ask", "arguments": {"q": "dos"}}, nombre="ask")
    assert r.json()["result"]["isError"] and "QUOTA_MINUTE" in r.json()["result"]["content"][0]["text"]
