"""L51: ETag/If-Match/412, importacion que se restaura si falla, auditoria sin texto, cuarentena con procedencia,
rutas de lectura para certeza-app (modo equipo) y backend `servidor` de la nube limitado al modo equipo."""
from __future__ import annotations

import hashlib
import json

import pytest
from conftest import auth, nota

CANARIO = "zorroazul-canario-7781"


def _kid(clave: str) -> str:
    return clave.split("_")[1]


def _nota_cuarentena(nombre: str, cuerpo: str) -> bytes:
    cab = (f"---\nname: {nombre}\ndescription: {nombre}\nconfirmada: 2026-12-10\nfuente: agente\n"
           "confianza: cuarentena\n---\n")
    return (cab + cuerpo + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# ETag, If-Match y 412
# ---------------------------------------------------------------------------
def test_etag_if_match_y_412_al_editar_a_la_vez(servidor):
    cli, _, esp, k = servidor
    # Una persona (clave confirmar): sus notas se guardan tal cual. Las de una clave de escritura entran en
    # cuarentena y su ETag es el de los bytes guardados (test_secfix_servidor).
    h = auth(k["a_confirmar"])
    v1 = nota("proveedor", "El proveedor de fibra es Zarzaluz.")
    r = cli.put("/v1/notas/notas/proveedor.md", content=v1, headers=h)
    etag1 = f'"sha256:{hashlib.sha256(v1).hexdigest()}"'
    assert r.status_code == 200 and r.headers["etag"] == etag1 == r.json()["etag"]
    g = cli.get("/v1/notas/notas/proveedor.md", headers=auth(k["a_lectura"]))
    assert g.status_code == 200 and g.content == v1 and g.headers["etag"] == etag1
    assert g.headers["content-type"].startswith("text/markdown")
    # Dos editores leen la misma revision: el primero gana, el segundo recibe 412 y no pisa nada.
    v2 = nota("proveedor", "El proveedor de fibra es Nubalia.")
    assert cli.put("/v1/notas/notas/proveedor.md", content=v2, headers={**h, "If-Match": etag1}).status_code == 200
    v3 = nota("proveedor", "El proveedor de fibra es Ondaverde.")
    r = cli.put("/v1/notas/notas/proveedor.md", content=v3, headers={**h, "If-Match": etag1})
    assert r.status_code == 412 and r.json()["error"] == "REVISION_CONFLICT"
    assert cli.get("/v1/notas/notas/proveedor.md", headers=h).content == v2
    assert cli.delete("/v1/notas/notas/proveedor.md", headers={**h, "If-Match": etag1}).status_code == 412
    etag2 = cli.get("/v1/notas/notas/proveedor.md", headers=h).headers["etag"]
    assert cli.put("/v1/notas/notas/proveedor.md", content=v3, headers={**h, "If-Match": f"W/{etag2}"}).status_code == 200
    # `*` exige que exista; sobre un archivo que no existe, 412.
    assert cli.put("/v1/notas/notas/nueva.md", content=v1, headers={**h, "If-Match": "*"}).status_code == 412
    assert cli.get("/v1/notas/notas/nueva.md", headers=h).status_code == 404
    etag3 = cli.get("/v1/notas/notas/proveedor.md", headers=h).headers["etag"]
    assert cli.delete("/v1/notas/notas/proveedor.md", headers={**h, "If-Match": etag3}).status_code == 200


def test_importar_exige_if_match_y_da_412_si_el_espacio_cambio(servidor):
    cli, _, esp, k = servidor
    h = auth(k["a_escritura"])
    cli.put("/v1/notas/notas/a.md", content=nota("a", "Primera version de la nota a."), headers=h)
    exp = cli.get("/v1/exportar", headers=h)
    etag = exp.headers["etag"]
    assert etag.startswith('"sha256:') and len(etag) == 2 + 7 + 64
    assert cli.post("/v1/importar", content=exp.content, headers=h).status_code == 428
    cli.put("/v1/notas/notas/b.md", content=nota("b", "Otra persona escribe entre medias."), headers=h)
    r = cli.post("/v1/importar", content=exp.content, headers={**h, "If-Match": etag})
    assert r.status_code == 412 and r.json()["error"] == "REVISION_CONFLICT"
    assert cli.get("/v1/notas/notas/b.md", headers=h).status_code == 200, "el 412 no toca nada"
    actual = cli.get("/v1/exportar", headers=h).headers["etag"]
    r = cli.post("/v1/importar", content=exp.content, headers={**h, "If-Match": actual})
    assert r.status_code == 200 and r.headers["etag"] == etag
    assert cli.get("/v1/notas/notas/b.md", headers=h).status_code == 404


# ---------------------------------------------------------------------------
# Importacion que falla a mitad: el espacio queda intacto
# ---------------------------------------------------------------------------
def _espacio_con_datos(datos):
    import uuid

    from certeza_server import almacen

    eid = str(uuid.uuid4())
    almacen.crear_espacio(datos, eid)
    esp = almacen.Espacio(datos, eid)
    esp.guardar({"memoria/notas/receta.md": nota("receta", "La paella lleva azafran y garrofon."),
                 "memoria/estado.md": "# Estado\n\n- Probar la restauracion.\n".encode()})
    esp.decidir("Menu", "Paella los domingos", "tradicion")
    return esp


def _foto(esp):
    from certeza_server.motor_ref import motor

    out = motor.ask_ctx(esp.contexto(), "que lleva la paella")
    return esp.etag(), esp.fuentes(), out["estado"], tuple(out.get("ids") or ())


@pytest.mark.parametrize("donde", ["dentro_de_la_transaccion", "despues_del_commit"])
def test_importacion_fallida_a_mitad_deja_el_espacio_intacto(datos, monkeypatch, donde):
    from certeza_server import almacen
    from certeza_server.motor_ref import paquete

    esp = _espacio_con_datos(datos)
    antes = _foto(esp)
    otro = paquete.pack({"memoria/notas/otra.md": nota("otra", "Contenido que no debe quedarse."),
                         "memoria/estado.md": b"# Estado\n\n- Otro.\n"})
    if donde == "dentro_de_la_transaccion":
        def roto(self, *a, **kw):
            raise RuntimeError("fallo a mitad del indexado")
        monkeypatch.setattr(almacen.Espacio, "_indexar", roto)
        with pytest.raises(RuntimeError):
            esp.importar(otro, [antes[0]])
    else:
        def no_integra(self, archivos):
            raise almacen.ErrorAlmacen("INTERNAL", "simulado")
        monkeypatch.setattr(almacen.Espacio, "_verificar_importacion", no_integra)
        restaurar, usadas = almacen.Espacio._restaurar_de, []
        monkeypatch.setattr(almacen.Espacio, "_restaurar_de", lambda self, o: (usadas.append(o), restaurar(self, o)))
        with pytest.raises(almacen.ErrorAlmacen):
            esp.importar(otro, [antes[0]])
        assert usadas == [esp.dir / almacen.ANTERIOR], "tras el COMMIT solo la copia previa puede deshacerlo"
    monkeypatch.undo()
    assert _foto(esp) == antes, "mismas fuentes, misma revision y mismas respuestas que antes"
    assert (esp.dir / almacen.ANTERIOR).is_file()
    # Y sigue funcionando: una importacion buena entra.
    assert esp.importar(otro, [esp.etag()])["archivos"] == 2
    esp.cerrar()


def test_importacion_fallida_por_la_api_responde_error_y_no_cambia_la_revision(servidor, monkeypatch):
    from certeza_server import almacen

    cli, _, esp, k = servidor
    h = auth(k["a_escritura"])
    cli.put("/v1/notas/notas/a.md", content=nota("a", "Nota que debe sobrevivir."), headers=h)
    otro = cli.get("/v1/exportar", headers=auth(k["b_escritura"])).content
    etag = cli.get("/v1/exportar", headers=h).headers["etag"]
    monkeypatch.setattr(almacen.Espacio, "_verificar_importacion",
                        lambda self, a: (_ for _ in ()).throw(almacen.ErrorAlmacen("INTERNAL")))
    r = cli.post("/v1/importar", content=otro, headers={**h, "If-Match": etag})
    assert r.status_code == 500 and r.json()["error"] == "INTERNAL"
    monkeypatch.undo()
    assert cli.get("/v1/exportar", headers=h).headers["etag"] == etag
    assert cli.get("/v1/notas/notas/a.md", headers=h).status_code == 200


# ---------------------------------------------------------------------------
# Auditoria (F31 en el servidor) y cuarentena con procedencia (F24 y riesgo O3)
# ---------------------------------------------------------------------------
def _mcp_moderna(cli, clave, nombre, argumentos):
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "agente-prueba", "version": "2"}}
    h = {**auth(clave), "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": nombre}
    return cli.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": nombre, "arguments": argumentos, "_meta": meta}}, headers=h)


def test_auditoria_solo_huellas_nunca_el_texto_canario(servidor, datos):
    from certeza_server import auditoria

    cli, _, esp, k = servidor
    h = auth(k["a_escritura"])
    assert cli.put(f"/v1/notas/notas/{CANARIO}.md", content=nota(CANARIO, f"Texto secreto {CANARIO}."),
                   headers=h).status_code == 200
    assert cli.post("/v1/ask", json={"q": f"que dice {CANARIO}"}, headers=h).status_code == 200
    assert cli.get(f"/v1/notas/notas/{CANARIO}.md", headers=h).status_code == 200
    assert cli.post("/v1/decide", json={"titulo": CANARIO, "decision": f"Decidido {CANARIO}"},
                    headers=h).status_code == 200
    r = _mcp_moderna(cli, k["a_escritura"], "ask", {"q": f"busca {CANARIO}"})
    assert r.status_code == 200
    assert cli.post("/v1/ask", json={"q": CANARIO}, headers=auth("cz_000000000000_mal")).status_code == 401
    carpeta = datos / "tenants" / esp["a"]
    crudo = (carpeta / auditoria.NOMBRE).read_bytes()
    assert CANARIO.encode() not in crudo and b"zorroazul" not in crudo
    regs = auditoria.leer(datos, esp["a"])
    assert [r["operacion"] for r in regs] == ["poner_nota", "ask", "leer_nota", "decide", "mcp:ask"]
    assert {r["canal"] for r in regs} == {"rest", "mcp"}
    assert all(r["identidad"] == f"clave:{_kid(k['a_escritura'])}" and r["resultado"] == "ok" for r in regs)
    assert all(len(r["huella"]) == 64 and set(r["huella"]) <= set("0123456789abcdef") for r in regs)
    assert regs[1]["huella"] == auditoria.huella({"q": f"que dice {CANARIO}"}), "la huella permite contar repeticiones"
    assert regs[-1]["cliente"] == "agente-prueba/2" and regs[-1]["cliente_fiable"] is False
    assert not (datos / "tenants" / esp["b"] / auditoria.NOMBRE).exists(), "cada espacio tiene su propio registro"


def test_escrituras_mcp_http_y_decide_entran_en_cuarentena_con_procedencia(servidor):
    cli, _, esp, k = servidor
    h = auth(k["a_escritura"])
    kid = _kid(k["a_escritura"])
    r = _mcp_moderna(cli, k["a_escritura"], "decide",
                     {"titulo": "Fibra", "decision": "Seguir con Zarzaluz", "motivo": "precio", "clave": "k-1"})
    texto = r.json()["result"]["content"][0]["text"]
    assert texto.startswith("Guardada [dec-") and texto.endswith("en cuarentena.")
    r = cli.post("/v1/decide", json={"titulo": "Router", "decision": "Cambiar el router", "agente": "bot-compras"},
                 headers=h)
    assert r.status_code == 200 and r.json()["confianza"] == "cuarentena"
    decs = {d["titulo"]: d for d in cli.get("/v1/decisiones", headers=h).json()["decisiones"]}
    assert decs["Fibra"]["estado"] == "cuarentena"
    assert decs["Fibra"]["procedencia"] == {"autor": f"clave:{kid}", "agente": "agente-prueba/2", "modelo": "",
                                            "canal": "mcp"}
    assert decs["Router"]["procedencia"] == {"autor": f"clave:{kid}", "agente": "bot-compras", "modelo": "",
                                             "canal": "servidor"}
    # La cuarentena se respeta en las respuestas: ask la marca y nunca la da como firme hasta confirmarla.
    out = cli.post("/v1/ask", json={"q": "cambiar el router"}, headers=h).json()
    assert out["banda"] == "VERIFICA" and "[CUARENTENA" in out["texto"]
    # Quien escribe no confirma (403); confirma una persona con permiso confirmar.
    assert cli.post("/v1/confirmar", json={"id": decs["Router"]["id"]}, headers=h).status_code == 403
    hc = auth(k["a_confirmar"])
    assert cli.post("/v1/confirmar", json={"id": decs["Router"]["id"]}, headers=hc).status_code == 200
    out = cli.post("/v1/ask", json={"q": "cambiar el router"}, headers=h).json()
    assert "[CUARENTENA" not in out["texto"]


# ---------------------------------------------------------------------------
# Rutas para certeza-app (modo equipo)
# ---------------------------------------------------------------------------
def test_rutas_de_la_app_notas_decisiones_cuarentena_y_confirmar(servidor):
    cli, _, esp, k = servidor
    h, hl, hc = auth(k["a_escritura"]), auth(k["a_lectura"]), auth(k["a_confirmar"])
    kid = _kid(k["a_confirmar"])
    # proveedor la escribe una persona (queda verificada); rumor, un agente con escritura (cuarentena).
    cli.put("/v1/notas/notas/proveedor.md", content=nota("proveedor", "El proveedor es Zarzaluz."), headers=hc)
    cli.put("/v1/notas/notas/rumor.md", content=_nota_cuarentena("rumor", "Dicen que suben precios."), headers=h)
    cli.put("/v1/notas/estado.md", content=b"# Estado\n\n- Hoy.\n", headers=h)
    # GET /v1/notas: listado con metadatos y ETag (solo memoria/, rutas como en PUT).
    lista = {n["ruta"]: n for n in cli.get("/v1/notas", headers=hl).json()["notas"]}
    assert set(lista) == {"notas/proveedor.md", "notas/rumor.md", "estado.md"}
    assert lista["notas/rumor.md"]["confianza"] == "cuarentena" and lista["notas/proveedor.md"]["confianza"] == "verificada"
    assert lista["estado.md"]["tipo"] == "estado" and lista["estado.md"]["tamano"] == len(b"# Estado\n\n- Hoy.\n")
    g = cli.get("/v1/notas/notas/proveedor.md", headers=hl)
    assert g.headers["etag"] == lista["notas/proveedor.md"]["etag"]
    assert cli.get("/v1/notas/../AGENTS.md", headers=hl).status_code in (400, 404)
    # GET /v1/decisiones: vigente, sustituida y cuarentena.
    d1 = cli.post("/v1/decide", json={"titulo": "Menu", "decision": "Paella"}, headers=h).json()["id"]
    d2 = cli.post("/v1/decide", json={"titulo": "Menu", "decision": "Fideua", "sustituye": d1}, headers=h).json()["id"]
    estados = {d["id"]: d["estado"] for d in cli.get("/v1/decisiones", headers=hl).json()["decisiones"]}
    assert estados == {d1: "sustituida", d2: "cuarentena"}
    # GET /v1/cuarentena: la bandeja.
    bandeja = cli.get("/v1/cuarentena", headers=hl).json()
    assert [d["id"] for d in bandeja["decisiones"]] == [d2]
    assert [n["ruta"] for n in bandeja["notas"]] == ["notas/rumor.md"]
    # POST /v1/confirmar: necesita permiso confirmar (o admin), nunca la clave que escribe, y anota la identidad.
    assert cli.post("/v1/confirmar", json={"id": d2}, headers=hl).status_code == 403
    assert cli.post("/v1/confirmar", json={"id": d2}, headers=h).status_code == 403
    assert cli.post("/v1/confirmar", json={"ruta": "notas/rumor.md"}, headers=h).status_code == 403
    assert cli.post("/v1/confirmar", json={"id": d2, "ruta": "notas/rumor.md"}, headers=hc).status_code == 400
    assert cli.post("/v1/confirmar", json={"id": "dec-000000000000"}, headers=hc).status_code == 404
    r = cli.post("/v1/confirmar", json={"id": d2}, headers=hc)
    assert r.status_code == 200 and r.json() == {"id": d2, "confirmada": True}
    assert cli.post("/v1/confirmar", json={"id": d2}, headers=hc).json()["confirmada"] is False
    dec = {d["id"]: d for d in cli.get("/v1/decisiones", headers=hl).json()["decisiones"]}
    assert dec[d2]["estado"] == "vigente" and dec[d2]["confirmacion"]["por"] == f"clave:{kid}"
    r = cli.post("/v1/confirmar", json={"ruta": "notas/rumor.md"}, headers=hc)
    assert r.status_code == 200 and r.json()["confirmada"] is True
    texto = cli.get("/v1/notas/notas/rumor.md", headers=hl).text
    assert "confianza: verificada" in texto and f"confirmada_por: clave:{kid}" in texto
    assert r.json()["etag"] == cli.get("/v1/notas/notas/rumor.md", headers=hl).headers["etag"]
    assert cli.get("/v1/cuarentena", headers=hl).json() == {"decisiones": [], "notas": []}
    assert cli.post("/v1/confirmar", json={"ruta": "estado.md"}, headers=hc).status_code == 400


def test_rutas_de_la_app_exigen_credencial_origen_y_aislamiento(servidor):
    cli, _, esp, k = servidor
    cli.put("/v1/notas/notas/a.md", content=nota("a", "Solo del espacio A."), headers=auth(k["a_escritura"]))
    for ruta in ("/v1/notas", "/v1/notas/notas/a.md", "/v1/decisiones", "/v1/cuarentena"):
        assert cli.get(ruta).status_code == 401
        assert cli.get(ruta, headers={**auth(k["a_lectura"]), "Origin": "https://malo.test"}).status_code == 403
        assert cli.get(ruta, headers={**auth(k["a_lectura"]), "Origin": "https://app.ejemplo.test"}).status_code == 200
    assert cli.post("/v1/confirmar", json={"id": "dec-1"}).status_code == 401
    assert cli.get("/v1/notas", headers=auth(k["b_escritura"])).json() == {"notas": []}
    assert cli.get("/v1/notas/notas/a.md", headers=auth(k["b_escritura"])).status_code == 404


# ---------------------------------------------------------------------------
# Backend `servidor` de la nube: solo en modo equipo
# ---------------------------------------------------------------------------
@pytest.fixture
def politica(monkeypatch):
    from certeza_server.motor_ref import motor

    motor.politica_desactivar()
    yield lambda modo: monkeypatch.setenv("CERTEZA_PRIVACIDAD", modo)
    motor.politica_desactivar()


def _transporte(cli):
    import httpx

    def manejar(req):
        cab = {k: v for k, v in req.headers.items() if k.lower() in ("authorization", "if-match", "content-type")}
        r = cli.request(req.method, req.url.raw_path.decode(), content=req.content, headers=cab)
        return httpx.Response(r.status_code, headers={k: v for k, v in r.headers.items() if k.lower() != "content-length"},
                              content=r.content)
    return httpx.MockTransport(manejar)


def test_backend_servidor_permitido_en_equipo_y_bloqueado_en_privado_y_air_gapped(servidor, politica):
    from certeza_server.motor_ref import motor
    from nube import backends

    cli, *_rest, k = servidor
    cfg = {"backend": "servidor", "url": "http://127.0.0.1:8080", "clave": k["a_escritura"]}
    for modo in ("privado", "air-gapped"):
        politica(modo)
        with pytest.raises(motor.politica_ErrorRed) as exc:
            backends.backend_from_config(cfg, transport=_transporte(cli))
        assert "servidor" in str(exc.value) or "air-gapped" in str(exc.value)
    politica("equipo")
    be = backends.backend_from_config(cfg, transport=_transporte(cli))
    assert isinstance(be, backends.ServidorBackend) and be.visibility() == "privado"
    with pytest.raises(backends.BackendError):
        be.list_project("x")
    with pytest.raises(backends.BackendError):
        backends.backend_from_config(dict(cfg, url="http://servidor.ejemplo.test"))  # sin TLS fuera del equipo
    be.close()


def test_backend_servidor_sincroniza_con_etag_e_if_match(servidor, politica):
    from nube import backends

    cli, _, esp, k = servidor
    politica("equipo")
    a = backends.backend_from_config({"backend": "servidor", "url": "http://127.0.0.1:8080",
                                      "clave": k["a_escritura"]}, transport=_transporte(cli))
    b = backends.backend_from_config({"backend": "servidor", "url": "http://127.0.0.1:8080/",
                                      "clave": k["b_escritura"]}, transport=_transporte(cli))
    cli.put("/v1/notas/notas/receta.md", content=nota("receta", "La paella lleva azafran."),
            headers=auth(k["a_escritura"]))
    paquete_a, etag_a = a.exportar()
    _, etag_b = b.exportar()
    nuevo = b.importar(paquete_a, etag_b)
    assert nuevo == etag_a, "B queda en la misma revision que A"
    with pytest.raises(backends.ConflictoRevision):
        b.importar(paquete_a, etag_b)  # revision vieja: 412, nunca se sobrescribe a ciegas
    with pytest.raises(backends.BackendError):
        b.importar(paquete_a, "")
    lectura = backends.ServidorBackend("http://127.0.0.1:8080", k["a_lectura"], transport=_transporte(cli))
    with pytest.raises(backends.BackendError, match="403"):
        lectura.importar(paquete_a, etag_a)
    for be in (a, b, lectura):
        be.close()


def test_registro_json_de_auditoria_es_una_linea_por_acceso(datos):
    from certeza_server import auditoria

    (datos / "tenants" / "x").mkdir(parents=True)
    assert auditoria.registrar(datos, "x", auditoria.entrada("ask", "rest", "clave:1", "Texto libre", {"q": 1}, 3))
    assert not auditoria.registrar(datos, "no-existe", {})
    reg = json.loads((datos / "tenants" / "x" / auditoria.NOMBRE).read_text(encoding="utf-8"))
    assert reg["resultado"] == "ERROR", "un resultado que no es un codigo nunca entra como texto"
