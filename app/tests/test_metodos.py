"""Pruebas de los 29 metodos del contrato contra el motor real: cada respuesta cumple app-rpc.schema.json y cada
metodo hace lo que dice (busqueda con recibo y a_fecha, decisiones por el motor, bandeja, ingesta, privacidad,
conectar, salud, examen y borrado por cliente). Sin modelos, sin red y sin la boveda real (conftest)."""
from __future__ import annotations

import datetime
import hashlib
import json
from pathlib import Path

import pytest
from ayuda_app import ESQUEMA, SECRETO, cumple, fallo, hablar, llamar, montar_rico

from certeza_app.metodos import METODOS, Contexto
from certeza_app.metodos.notas import etag_de


@pytest.fixture
def ctx(proyecto) -> Contexto:
    c = Contexto(proyecto.resolve())
    object.__setattr__(c, "ids", montar_rico(c.raiz))  # Contexto es inmutable
    return c


def _wa(lineas: list[tuple[str, str, str]]) -> str:
    return "".join(f"{f.split()[0]}, {f.split()[1]} - {a}: {t}\n" for f, a, t in lineas)


@pytest.fixture
def chat(tmp_path) -> Path:
    p = tmp_path / "chat.txt"
    p.write_text(_wa([("10/01/2026 09:00", "Ana", "¿Cuánto cuesta el envío urgente?"),
                      ("10/01/2026 09:05", "Luis", "La tarifa del urgente es 50 euros"),
                      ("15/05/2026 10:02", "Luis", "Desde hoy subimos el urgente a 65 €")]), encoding="utf-8")
    return p


def _lote(ctx, chat) -> str:
    res = llamar(ctx, "ingesta.preparar", archivo=str(chat), modo="agente")
    lote = res["lotes"][0]
    entrada = json.loads((ctx.memoria / ".mem" / "ingesta" / "lotes" / lote / "entrada.json").read_text("utf-8"))
    msg = next(m["id"] for m in entrada["mensajes"] if "65" in m["texto"])
    hecho = {"tema": "Tarifas de envio", "entidad": "envio urgente", "atributo": "tarifa", "valor": "65 €",
             "texto": "La tarifa del envío urgente es 65 €.", "desde": "2026-05-15", "msgs": [msg], "tipo": "decision"}
    (ctx.memoria / ".mem" / "ingesta" / "lotes" / lote / "resultado.json").write_text(
        json.dumps({"lote": lote, "hechos": [hecho]}, ensure_ascii=False), encoding="utf-8")
    return lote


def _respaldo(ctx) -> str:
    return llamar(ctx, "conectar.aplicar", clientes=["claude-code"])["respaldo"]


# Un caso feliz por metodo: (metodo) -> funcion(ctx, chat) que devuelve los parametros.
CASOS = {
    "sistema.info": lambda c, ch: {},
    "sistema.ping": lambda c, ch: {},
    "notas.listar": lambda c, ch: {},
    "notas.leer": lambda c, ch: {"ruta": "notas/cuota.md"},
    "notas.escribir": lambda c, ch: {"ruta": "notas/cuota.md", "contenido": "# Cuota\n",
                                     "etag_base": etag_de((c.memoria / "notas" / "cuota.md").read_bytes())},
    "notas.crear": lambda c, ch: {"ruta": "notas/nueva.md", "contenido": "# Nueva\n"},
    "buscar.ask": lambda c, ch: {"q": "cuota mensual de la API", "recibo": True},
    "buscar.search": lambda c, ch: {"q": "plazo devolucion", "limite": 5},
    "buscar.expand": lambda c, ch: {"id": c.ids["nueva"], "q": "plazo"},
    "decisiones.listar": lambda c, ch: {},
    "decisiones.decidir": lambda c, ch: {"titulo": "Horario", "decision": "Abrimos a las 9", "clave": "k1"},
    "decisiones.sustituir": lambda c, ch: {"sustituye": c.ids["nueva"], "titulo": "Plazo", "decision": "7 dias"},
    "bandeja.listar": lambda c, ch: {},
    "bandeja.aprobar": lambda c, ch: {"id": c.ids["cuarentena"]},
    "bandeja.rechazar": lambda c, ch: {"ruta": "notas/importada.md", "motivo": "no es cierto"},
    "ingesta.analizar": lambda c, ch: {"archivo": str(ch)},
    "ingesta.preparar": lambda c, ch: {"archivo": str(ch), "modo": "sin-llm", "simular": True},
    "ingesta.aplicar": lambda c, ch: {"lote": _lote(c, ch)},
    "ingesta.deshacer": lambda c, ch: {"lote": (lambda lo: (llamar(c, "ingesta.aplicar", lote=lo), lo)[1])(
        _lote(c, ch))},
    "privacidad.estado": lambda c, ch: {},
    "privacidad.fijar": lambda c, ch: {"modo": "air-gapped"},
    "accesos.listar": lambda c, ch: {"limite": 10},
    "informe.aepd": lambda c, ch: {},
    "conectar.detectar": lambda c, ch: {},
    "conectar.aplicar": lambda c, ch: {"clientes": ["claude-code"]},
    "conectar.restaurar": lambda c, ch: {"respaldo": _respaldo(c)},
    "salud.resumen": lambda c, ch: {},
    "examen.ejecutar": lambda c, ch: {},
    "cliente.borrar": lambda c, ch: {"cliente": "cliente-a", "simular": True},
}


def test_hay_un_caso_por_metodo_del_contrato():
    assert set(CASOS) == set(ESQUEMA["x-metodos"]) == set(METODOS)


@pytest.mark.parametrize("metodo", sorted(CASOS))
def test_cada_metodo_cumple_el_contrato(ctx, chat, metodo):
    params = CASOS[metodo](ctx, chat)
    cumple(metodo, "params", params)
    res = llamar(ctx, metodo, **params)
    cumple(metodo, "result", res)


@pytest.mark.parametrize("metodo", sorted(CASOS))
def test_cada_metodo_rechaza_parametros_desconocidos(ctx, metodo):
    r = hablar(ctx, metodo, {"__desconocido__": 1})
    assert r["error"]["code"] == -32602 and r["error"]["data"]["codigo"] in ("PARAMETRO_DESCONOCIDO",
                                                                             "PARAMETRO_INVALIDO")


# ---------------------------------------------------------------------
# Busqueda
# ---------------------------------------------------------------------
def test_ask_con_recibo_verificable(ctx):
    res = llamar(ctx, "buscar.ask", q="cuota mensual de la API", recibo=True)
    assert res["estado"] == "respuesta" and res["banda"] in ("FIRME", "VERIFICA") and res["ids"]
    assert "5000" in res["texto"] and res["top"]["file"] == "memoria/notas/cuota.md"
    datos = (ctx.memoria / "notas" / "cuota.md").read_bytes()
    assert res["recibo"].startswith("[RECIBO] memoria/notas/cuota.md:L")
    assert f"sha256:{hashlib.sha256(datos).hexdigest()[:16]}" in res["recibo"] and "5000 euros" in res["recibo"]


def test_ask_sin_resultados_se_abstiene(ctx):
    res = llamar(ctx, "buscar.ask", q="xqzv tlnw brmk 4417 jufo")
    assert res["estado"] == "sin_resultados" and res["ids"] == []


def test_ask_sustituida_no_sale_y_a_fecha_si(ctx):
    hoy = llamar(ctx, "buscar.ask", q="plazo de devolucion", alt=["dias para devolver"])
    assert ctx.ids["vieja"] not in hoy["ids"] and "14" in hoy["texto"]
    antes = llamar(ctx, "buscar.ask", q="plazo de devolucion", a_fecha="2000-01-01")
    cumple("buscar.ask", "result", antes)
    assert antes["estado"] == "no_consta" and antes["banda"] == "NO CONSTA" and antes["a_fecha"] == "2000-01-01"
    assert antes["texto"].startswith("[A FECHA 2000-01-01]")
    assert fallo(ctx, "buscar.ask", q="x", a_fecha="2026-02-30")[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "buscar.ask", q="x", alt=["a"] * 6)[:2] == (-32602, "PARAMETRO_INVALIDO")


def test_ask_con_capa_privada(ctx, tmp_path):
    priv = tmp_path / "privada"
    (priv / "memoria" / "notas").mkdir(parents=True)
    (priv / "memoria" / "notas" / "llave.md").write_text("# Taquilla\n\nLa taquilla del gimnasio es la 42.\n",
                                                         encoding="utf-8")
    cfg = ctx.memoria / ".mem-config.json"
    cfg.write_text(json.dumps({"capas": {"privada": {"carpeta": str(priv)}}}), encoding="utf-8")
    res = llamar(ctx, "buscar.ask", q="taquilla del gimnasio")
    cumple("buscar.ask", "result", res)
    assert {c["capa"] for c in res["capas"]} >= {"proyecto", "privada"} and "42" in res["texto"]
    busq = llamar(ctx, "buscar.search", q="taquilla gimnasio")
    priv_ids = [r["id"] for r in busq["resultados"] if r.get("capa") == "privada"]
    assert priv_ids and priv_ids[0].startswith("privada:")
    assert "42" in llamar(ctx, "buscar.expand", id=priv_ids[0])["texto"]


def test_search_y_expand(ctx):
    res = llamar(ctx, "buscar.search", q="plazo devolucion")
    assert ctx.ids["vieja"] not in [r["id"] for r in res["resultados"]]
    con = llamar(ctx, "buscar.search", q="plazo devolucion", incluir_sustituidas=True)
    assert ctx.ids["vieja"] in [r["id"] for r in con["resultados"]]
    assert "14 dias" in llamar(ctx, "buscar.expand", id=ctx.ids["nueva"])["texto"]
    assert fallo(ctx, "buscar.expand", id="dec-noexiste")[:2] == (-32000, "NO_EXISTE")
    assert fallo(ctx, "buscar.search", q="x", limite=51)[:2] == (-32602, "PARAMETRO_INVALIDO")


def test_barrera_de_secretos_en_la_salida(ctx):
    nota = ctx.memoria / "notas" / "fuga.md"
    nota.write_text(f"# Fuga\n\nLa credencial del proveedor fugado es {SECRETO}\n", encoding="utf-8")
    for metodo, params in (("buscar.ask", {"q": "credencial del proveedor fugado"}),
                           ("buscar.search", {"q": "credencial proveedor fugado"})):
        r = hablar(ctx, metodo, params)
        assert SECRETO not in json.dumps(r)
        if "error" in r:
            assert r["error"]["data"]["codigo"] == "SECRETO_BLOQUEADO"


# ---------------------------------------------------------------------
# Decisiones
# ---------------------------------------------------------------------
def test_listar_decisiones_con_cadena_estados_y_procedencia(ctx):
    ds = {d["id"]: d for d in llamar(ctx, "decisiones.listar")["decisiones"]}
    vieja, nueva, cuar = ds[ctx.ids["vieja"]], ds[ctx.ids["nueva"]], ds[ctx.ids["cuarentena"]]
    assert vieja["estado"] == "sustituida" and vieja["sustituida_por"] == nueva["id"] and not vieja["anulada"]
    assert nueva["estado"] == "vigente" and nueva["sustituye"] == vieja["id"]
    assert vieja["cadena"] == nueva["cadena"] == [vieja["id"], nueva["id"]]
    assert cuar["estado"] == "cuarentena" and cuar["procedencia"]["agente"] == "bot/1.0"
    assert ds[ctx.ids["cita"]]["referencias"] == ["memoria/notas/precios.md"]


def test_decidir_y_sustituir_por_el_motor(ctx):
    jsonl = ctx.memoria / "decisiones.jsonl"
    lineas = jsonl.read_bytes().count(b"\n")
    r1 = llamar(ctx, "decisiones.decidir", titulo="Horario", decision="Abrimos a las 9", motivo="clientes",
                descartado="a las 8", responde_a="a que hora abris", clave="op-1")
    assert r1["reutilizada"] is False and r1["confianza"] == "verificada"
    r2 = llamar(ctx, "decisiones.decidir", titulo="Horario", decision="Abrimos a las 9", motivo="clientes",
                descartado="a las 8", responde_a="a que hora abris", clave="op-1")
    assert r2 == dict(r1, reutilizada=True)
    assert fallo(ctx, "decisiones.decidir", titulo="Horario", decision="Otra", clave="op-1")[:2] == \
        (-32000, "CONFLICTO")
    assert jsonl.read_bytes().count(b"\n") == lineas + 1
    rec = json.loads(jsonl.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["procedencia"]["canal"] == "consola" and rec["responde_a"] == "a que hora abris"
    s = llamar(ctx, "decisiones.sustituir", sustituye=r1["id"], titulo="Horario", decision="Abrimos a las 10")
    ds = {d["id"]: d for d in llamar(ctx, "decisiones.listar")["decisiones"]}
    assert ds[r1["id"]]["sustituida_por"] == s["id"] and ds[s["id"]]["estado"] == "vigente"
    code, codigo, data = fallo(ctx, "decisiones.sustituir", sustituye=r1["id"], titulo="x", decision="y")
    assert (code, codigo, data["vigente"]) == (-32000, "CONFLICTO", s["id"])
    assert fallo(ctx, "decisiones.sustituir", sustituye="dec-000000000000", titulo="x", decision="y")[:2] == \
        (-32000, "NO_EXISTE")
    assert fallo(ctx, "decisiones.decidir", titulo="Clave", decision=f"usa {SECRETO}")[:2] == \
        (-32000, "SECRETO_BLOQUEADO")
    assert fallo(ctx, "decisiones.decidir", titulo="", decision="x")[:2] == (-32602, "PARAMETRO_INVALIDO")


# ---------------------------------------------------------------------
# Bandeja
# ---------------------------------------------------------------------
def test_bandeja_lista_con_procedencia_y_avisos_pii(ctx):
    b = llamar(ctx, "bandeja.listar")
    assert [d["id"] for d in b["decisiones"]] == [ctx.ids["cuarentena"]]
    d = b["decisiones"][0]
    assert d["agente"] == "bot/1.0" and d["modelo"] == "modelo-x" and d["canal"] == "mcp"
    notas = {n["ruta"]: n for n in b["notas"]}
    assert set(notas) == {"notas/importada.md", "notas/vieja.md"}
    imp = notas["notas/importada.md"]
    assert imp["motivos"] == ["cuarentena"] and imp["autor"] == "Ana" and imp["modelo"] == "modelo-x"
    assert imp["fuente"] == "chat de soporte" and imp["fecha"] == "2099-01-01"
    assert {"tipo": "email", "linea": 11} in imp["avisos_pii"] and "ana.lopez" not in json.dumps(b)
    assert notas["notas/vieja.md"]["motivos"] == ["revisar"]


def test_bandeja_aprobar_llama_al_confirm_del_motor(ctx):
    r = llamar(ctx, "bandeja.aprobar", id=ctx.ids["cuarentena"])
    assert r == {"id": ctx.ids["cuarentena"], "confirmada": True}
    d = next(x for x in llamar(ctx, "decisiones.listar")["decisiones"] if x["id"] == ctx.ids["cuarentena"])
    assert d["estado"] == "vigente" and d["confirmacion"]["fecha"] == datetime.date.today().isoformat()
    r = llamar(ctx, "bandeja.aprobar", ruta="notas/importada.md")
    texto = (ctx.memoria / "notas" / "importada.md").read_text(encoding="utf-8")
    assert "confianza: verificada" in texto and "confirmada_por:" in texto
    assert r["etag"] == etag_de((ctx.memoria / "notas" / "importada.md").read_bytes())
    assert llamar(ctx, "bandeja.listar")["decisiones"] == []
    assert fallo(ctx, "bandeja.aprobar", id="dec-000000000000")[:2] == (-32000, "NO_EXISTE")
    assert fallo(ctx, "bandeja.aprobar", id="x", ruta="notas/cuota.md")[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "bandeja.aprobar", ruta="lecciones.md")[:2][0] == -32602


def test_bandeja_rechazar_va_a_la_papelera_y_purga_a_los_30_dias(ctx):
    from certeza_app.metodos import bandeja

    nota = ctx.memoria / "notas" / "importada.md"
    datos = nota.read_bytes()
    assert llamar(ctx, "bandeja.rechazar", ruta="notas/importada.md", motivo="falso")["rechazada"] is True
    assert not nota.exists()
    papelera = ctx.memoria / ".mem" / "papelera-bandeja"
    copias = [p for p in papelera.iterdir() if p.name.endswith("importada.md")]
    assert len(copias) == 1 and copias[0].read_bytes() == datos
    registro = [json.loads(x) for x in (papelera / "registro.jsonl").read_text(encoding="utf-8").splitlines()]
    assert registro[-1]["tipo"] == "nota" and registro[-1]["sha256"] == hashlib.sha256(datos).hexdigest()
    assert registro[-1]["retencion_dias"] == 30 and registro[-1]["motivo"] == "falso"
    # Decision: se anula con una linea nueva; su ultimo registro queda en la papelera.
    jsonl = (ctx.memoria / "decisiones.jsonl").read_bytes()
    assert llamar(ctx, "bandeja.rechazar", id=ctx.ids["cuarentena"])["rechazada"] is True
    assert (ctx.memoria / "decisiones.jsonl").read_bytes().startswith(jsonl)  # solo crece
    d = next(x for x in llamar(ctx, "decisiones.listar")["decisiones"] if x["id"] == ctx.ids["cuarentena"])
    assert d["estado"] == "sustituida" and d["anulada"] is True
    huella = hashlib.sha256(ctx.ids["cuarentena"].encode("utf-8")).hexdigest()[:16]
    assert any(p.name.endswith(f"-{huella}.json") for p in papelera.iterdir())
    # Lo verificado no esta en la bandeja.
    assert fallo(ctx, "bandeja.rechazar", id=ctx.ids["nueva"])[:2] == (-32000, "CONFLICTO")
    assert fallo(ctx, "bandeja.rechazar", ruta="notas/cuota.md")[:2] == (-32000, "CONFLICTO")
    # Purga: lo de hace mas de 30 dias se va; lo reciente y el registro se quedan.
    viejo = papelera / "20000101T000000-000000-abcd-x.md"
    viejo.write_bytes(b"x")
    assert bandeja.purgar(papelera, datetime.datetime.now(datetime.timezone.utc)) == 1
    assert not viejo.exists() and copias[0].exists() and (papelera / "registro.jsonl").exists()


# ---------------------------------------------------------------------
# Ingesta
# ---------------------------------------------------------------------
def test_ingesta_analizar_preparar_aplicar_y_deshacer(ctx, chat):
    an = llamar(ctx, "ingesta.analizar", archivo=str(chat))
    assert an["formato"] == "whatsapp" and an["mensajes"] == 3 and an["nuevos"] == 3
    lote = _lote(ctx, chat)
    sim = llamar(ctx, "ingesta.aplicar", lote=lote, simular=True)
    assert sim["dry_run"] is True
    antes = (ctx.memoria / "decisiones.jsonl").read_bytes()
    ap = llamar(ctx, "ingesta.aplicar", lote=lote)
    assert len(ap["decisiones_creadas"]) == 1 and (ctx.memoria / "decisiones.jsonl").read_bytes() != antes
    de = llamar(ctx, "ingesta.deshacer", lote=lote)
    assert de["decisiones_anuladas"] == ap["decisiones_creadas"]
    assert fallo(ctx, "ingesta.deshacer", lote=lote)[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "ingesta.aplicar", lote="../../x")[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "ingesta.analizar", archivo="relativo.txt")[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "ingesta.analizar", archivo="\\\\servidor\\share\\x.txt")[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "ingesta.analizar", archivo=str(chat.parent / "no.txt"))[:2] == (-32000, "NO_EXISTE")


# ---------------------------------------------------------------------
# Privacidad, accesos e informe
# ---------------------------------------------------------------------
def test_privacidad_estado_y_fijar_con_confirmacion_de_bajada(ctx):
    est = llamar(ctx, "privacidad.estado")
    assert est["modo"] == "privado" and est["guarda_necesaria"] is False
    assert llamar(ctx, "privacidad.fijar", modo="air-gapped") == {"privacidad": "air-gapped",
                                                                 "modo_efectivo": "air-gapped"}
    est = llamar(ctx, "privacidad.estado")
    assert est["modo"] == "air-gapped" and est["guarda_activa"] is True and est["origen"] == "proyecto"
    code, codigo, data = fallo(ctx, "privacidad.fijar", modo="privado")
    assert (code, codigo, data["modo_actual"]) == (-32000, "CONFIRMACION_NECESARIA", "air-gapped")
    assert json.loads((ctx.memoria / ".mem-config.json").read_text("utf-8"))["privacidad"] == "air-gapped"
    r = llamar(ctx, "privacidad.fijar", modo="privado", confirmar_bajada=True)
    assert r["privacidad"] == "privado"
    assert fallo(ctx, "privacidad.fijar", modo="abierto")[:2] == (-32602, "PARAMETRO_INVALIDO")


def test_accesos_solo_huellas_de_la_mas_nueva_a_la_mas_antigua(ctx):
    acc = ctx.memoria / ".mem" / "accesos.jsonl"
    acc.parent.mkdir(exist_ok=True)
    lineas = [{"ts": f"2026-12-0{i}T10:00:00Z", "herramienta": "ask", "cliente": "Claude Code/2.0",
               "cliente_fiable": False, "resultado": "ok", "huella": f"{i:016x}", "ms": 1.5 * i} for i in range(1, 6)]
    lineas[2]["texto"] = "no deberia salir"
    lineas[3]["cliente"] = SECRETO[:60]
    acc.write_text("\n".join(json.dumps(x) for x in lineas) + "\nbasura\n", encoding="utf-8")
    res = llamar(ctx, "accesos.listar", limite=3)
    cumple("accesos.listar", "result", res)
    assert [a["huella"] for a in res["accesos"]] == [f"{i:016x}" for i in (5, 4, 3)]
    assert res["accesos"][1]["cliente"] == "" and "no deberia salir" not in json.dumps(res)
    assert llamar(ctx, "accesos.listar")["accesos"][-1]["huella"] == f"{1:016x}"


def test_informe_aepd_con_hechos_medidos(ctx):
    res = llamar(ctx, "informe.aepd")
    assert res["hechos"]["decisiones"] == 4 and res["hechos"]["cuarentena"] == 1
    assert res["fuentes"] and all(f.startswith("https://www.aepd.es/") for f in res["fuentes"])
    assert "{" not in res["texto"].split("https://")[0] or "proyecto" in res["texto"]


# ---------------------------------------------------------------------
# Conectar
# ---------------------------------------------------------------------
def test_conectar_detectar_aplicar_y_restaurar_con_copia(ctx):
    det = llamar(ctx, "conectar.detectar")
    assert {c["cliente"] for c in det["clientes"]} == set(ESQUEMA["$defs"]["IdCliente"]["enum"])
    mcp = ctx.raiz / ".mcp.json"
    mcp.write_text('{"mcpServers": {"otro": {"command": "x"}}}\n', encoding="utf-8")
    original = mcp.read_bytes()
    ap = llamar(ctx, "conectar.aplicar", clientes=["claude-code"])
    assert ap["aplicado"] is True and ap["clientes"][0]["accion"] == "actualizar" and ap["respaldo"]
    assert "certeza" in json.loads(mcp.read_text("utf-8"))["mcpServers"]
    copia = Path.home() / ".certeza" / "respaldos" / "conectar" / ap["respaldo"]
    assert (copia / "original").read_bytes() == original
    assert llamar(ctx, "conectar.restaurar", respaldo=ap["respaldo"])["ok"] is True
    assert mcp.read_bytes() == original
    assert fallo(ctx, "conectar.restaurar", respaldo="no-existe")[:2] == (-32000, "NO_EXISTE")
    assert fallo(ctx, "conectar.restaurar", respaldo="../x")[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "conectar.aplicar", clientes=["inventado"])[:2] == (-32602, "PARAMETRO_INVALIDO")
    assert fallo(ctx, "conectar.aplicar", clientes=[])[:2] == (-32602, "PARAMETRO_INVALIDO")


# ---------------------------------------------------------------------
# Salud, examen y borrado por cliente
# ---------------------------------------------------------------------
def _foto(raiz: Path) -> dict:
    return {p.relative_to(raiz).as_posix(): p.read_bytes() for p in (raiz / "memoria").rglob("*")
            if p.is_file() and "/.mem/" not in p.as_posix()}


def test_salud_con_formulas(ctx):
    res = llamar(ctx, "salud.resumen")
    assert res["proyecto"] == ctx.raiz.name and res["salud"]["formula"]
    assert all(m["formula"] for m in res["metricas"].values())


def test_examen_sobre_copia_no_cambia_la_memoria(ctx):
    antes = _foto(ctx.raiz)
    res = llamar(ctx, "examen.ejecutar")
    assert res["modo"] == "lexico" and res["preguntas"] == len(res["detalle"]) >= 2
    assert any(d["tipo"] == "inventada" for d in res["detalle"])
    assert _foto(ctx.raiz) == antes


def test_cliente_borrar_simular_confirmar_y_certificado(ctx):
    (ctx.memoria / ".mem-config.json").write_text('{"privacidad": "air-gapped"}', encoding="utf-8")  # sin nube
    datos = ctx.memoria / "clientes" / "cliente-a"
    datos.mkdir(parents=True)
    (datos / "ficha.md").write_text("# Cliente A\n", encoding="utf-8")
    sim = llamar(ctx, "cliente.borrar", cliente="cliente-a", simular=True)
    assert sim["accion"] == "simulado" and datos.exists()
    assert fallo(ctx, "cliente.borrar", cliente="cliente-a", simular=False)[:2] == (-32000, "CONFIRMACION_NECESARIA")
    assert fallo(ctx, "cliente.borrar", cliente="cliente-a", simular=False, confirmar="cliente-b")[:2] == \
        (-32000, "CONFIRMACION_NECESARIA")
    res = llamar(ctx, "cliente.borrar", cliente="cliente-a", simular=False, confirmar="cliente-a")
    cumple("cliente.borrar", "result", res)
    assert res["accion"] == "borrado" and not datos.exists()
    cert = Path(res["certificado"])
    assert cert.parent == ctx.memoria / ".mem" / "certificados-borrado" and cert.is_file()
    assert "huella_sha256" in json.loads(cert.read_text("utf-8"))
