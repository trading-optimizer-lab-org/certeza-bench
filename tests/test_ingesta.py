"""Pruebas de `certeza ingerir` y `certeza consolidar` (sin modelos ni red)."""
from __future__ import annotations

import json
import mailbox
import os
import subprocess
import sys
import time
import zipfile
from datetime import date
from pathlib import Path

import pytest

from conftest import RAIZ, crear_proyecto, nota
from ingesta import IngestaError, config_ingesta, escribir, flujo
from ingesta.formatos import detectar_orden, leer
from ingesta.limpieza import Limpiador, canonico, iban_valido
from ingesta.lotes import cargar_entrada
from ingesta.validar import cifras_cubiertas, responde_a, validar_hecho

IBAN = "ES91 2100 0418 4502 0005 1332"


def wa(lineas: list[tuple[str, str, str]]) -> str:
    """[(fecha 'dd/mm/aaaa HH:MM', autor, texto)] -> export Android."""
    return "".join(f"{f.split()[0]}, {f.split()[1]} - {a}: {t}\n" for f, a, t in lineas)


def chat_basico(tmp_path: Path, nombre: str = "chat.txt") -> Path:
    p = tmp_path / nombre
    p.write_text(wa([
        ("10/01/2026 09:00", "Ana", "¿Cuánto cuesta el envío urgente?"),
        ("10/01/2026 09:05", "Luis", "La tarifa del urgente es 50 euros"),
        ("10/01/2026 09:06", "Luis", "la contraseña del wifi es Perro2024"),
        ("10/01/2026 09:07", "Ana", "ok"),
        ("15/05/2026 10:00", "Ana", "¿Sigue igual el precio del urgente?"),
        ("15/05/2026 10:02", "Luis", "Desde hoy subimos el urgente a 65 €"),
        ("15/05/2026 10:03", "Luis", "mi móvil es 612 345 678 y el pin de la alarma es 4512"),
        ("16/05/2026 11:00", "Marta", f"Pagad en {IBAN}; mi DNI es 12345678Z"),
    ]), encoding="utf-8")
    return p


def resultado(root: Path, lote: str, hechos: list[dict]) -> Path:
    p = root / "memoria" / ".mem" / "ingesta" / "lotes" / lote / "resultado.json"
    p.write_text(json.dumps({"lote": lote, "hechos": hechos}, ensure_ascii=False), encoding="utf-8")
    return p


def ids_por_texto(root: Path, lote: str) -> dict[str, str]:
    e = cargar_entrada(root, lote)
    return {m["texto"]: m["id"] for m in e["mensajes"] + e["contexto"]}


def buscar_id(ids: dict[str, str], trozo: str) -> str:
    return next(v for k, v in ids.items() if trozo in k)


def hecho(valor: str, desde: str, msg: str, texto: str = "", tipo: str = "decision", **extra) -> dict:
    h = {"tema": "Tarifas de envio", "entidad": "envio urgente", "atributo": "tarifa", "valor": valor,
         "texto": texto or f"La tarifa del envío urgente es {valor}.", "desde": desde, "msgs": [msg], "tipo": tipo}
    h.update(extra)
    return h


def foto(root: Path) -> dict[str, bytes]:
    """Bytes de memoria/ visibles (sin .mem ni decisiones, que solo crecen)."""
    out = {}
    for p in (root / "memoria").rglob("*"):
        rel = p.relative_to(root).as_posix()
        if p.is_file() and "/.mem/" not in rel and not rel.endswith(("decisiones.jsonl", "decisiones-indice.md")):
            out[rel] = p.read_bytes()
    return out


def todo_el_disco(root: Path) -> bytes:
    return b"".join(p.read_bytes() for p in (root / "memoria").rglob("*") if p.is_file() and p.name != "mem.py")


# --------------------------------------------------------------------------- limpieza
@pytest.mark.parametrize("texto,secreto", [
    ("la contraseña del wifi es Perro2024.", "Perro2024"),
    ("el pin de la alarma es 4512", "4512"),
    ("mi clave es gatito", "gatito"),
    ("password is hunter22", "hunter22"),
    ("The password for the router is Tr0mpeta", "Tr0mpeta"),
    ("contraseña: Gato_77", "Gato_77"),
    ("PIN 7788 para la caja", "7788"),
    ("codigo de la puerta: 3141", "3141"),
    ("la clave del wifi de la oficina es lunanueva", "lunanueva"),
    ("el token de github es ghp_" + "a" * 36, "ghp_" + "a" * 36),
    ("usa sk-ant-api03-" + "Z" * 30, "sk-ant-api03-" + "Z" * 30),
    ("la contraseña nueva es Mesa.Azul.7", "Mesa.Azul.7"),
    ("tarjeta 4111 1111 1111 1111 caduca pronto", "4111 1111 1111 1111"),
    ("la contraseña es Ab.cd123", "Ab.cd123"),
    ("mi contraseña es Pa!ss99word. Luego hablamos", "Pa!ss99word"),
])
def test_secretos_en_lenguaje_natural_siempre_tapados(texto, secreto):
    for pol in ({}, {"conservar_pii": True}, {"anonimizar_pii": True}):
        limpio = Limpiador(**pol).limpiar(texto)
        assert secreto not in limpio, (pol, limpio)
        assert secreto[len(secreto) // 2:] not in limpio, (pol, limpio)  # ni un trozo tras el marcador
        assert "[" in limpio


@pytest.mark.parametrize("texto", [
    "La clave es que el cliente pague 65 €", "es clave que lleguemos", "el código postal es 28001",
    "Tokens: 1700 por acierto", "la contraseña es la de siempre", "pin the dependency to 2.3.1",
    "La tarifa del urgente es 50 euros",
])
def test_frases_normales_no_se_tapan(texto):
    assert Limpiador().limpiar(texto) == texto


def test_politica_de_datos_personales():
    texto = f"Llama al 612 345 678 o escribe a ana.lopez@example.com. IBAN {IBAN}, DNI 12345678Z, NIE X1234567L"
    por_defecto = Limpiador()
    t = por_defecto.limpiar(texto)
    assert "612 345 678" in t and "ana.lopez@example.com" in t
    assert IBAN not in t and "12345678Z" not in t and "X1234567L" not in t
    assert "[IBAN-1]" in t and "[DNI-" in t
    rep = por_defecto.informe()
    assert rep["tapados"] == {"dni": 2, "iban": 1} and rep["conservados"] == {"email": 1, "telefono": 1}
    t2 = Limpiador(conservar_pii=True).limpiar(texto)
    assert IBAN in t2 and "12345678Z" in t2
    t3 = Limpiador(anonimizar_pii=True).limpiar(texto)
    assert "612 345 678" not in t3 and "ana.lopez" not in t3 and "[TEL-1]" in t3 and "[EMAIL-1]" in t3
    with pytest.raises(ValueError):
        Limpiador(anonimizar_pii=True, conservar_pii=True)


def test_iban_y_dni_solo_con_digito_de_control_valido():
    assert iban_valido(IBAN)
    assert not iban_valido("ES00 2100 0418 4502 0005 1332")
    assert Limpiador().limpiar("ref 12345678A") == "ref 12345678A"  # letra que no cuadra y sin la palabra DNI
    assert "12345678A" not in Limpiador().limpiar("DNI 12345678A")


def test_seudonimos_estables_y_canonico_sin_numerar():
    tabla: dict = {}
    a = Limpiador(anonimizar_pii=True, seudonimos=tabla).limpiar("612 345 678 y 699 111 222")
    b = Limpiador(anonimizar_pii=True, seudonimos=tabla).limpiar("otra vez 612345678")
    assert a == "[TEL-1] y [TEL-2]" and b == "otra vez [TEL-1]"
    assert "612" not in json.dumps(tabla)  # solo huellas, nunca el valor
    assert canonico("pin 4512 y 612 345 678") == "pin [PIN] y [TEL]"


# --------------------------------------------------------------------------- formatos
def test_whatsapp_iphone_y_android_con_lineas_continuadas(tmp_path):
    ios = tmp_path / "ios.txt"
    ios.write_text("‎[05/03/2024, 14:02:11] Grupo: ‎Los mensajes y las llamadas están cifrados de extremo "
                   "a extremo.\n[05/03/2024, 14:02:11] Ana: hola\nsegunda línea\n[13/03/2024, 9:05:00] Luis: vale "
                   "<Se editó este mensaje.>\n", encoding="utf-8")
    lec = leer(ios)
    assert lec.formato == "whatsapp" and lec.meta["orden_fecha"] == "dmy"
    assert [(m.fecha, m.autor, m.texto) for m in lec.mensajes] == [
        ("2024-03-05 14:02:11", "Ana", "hola\nsegunda línea"), ("2024-03-13 09:05:00", "Luis", "vale")]
    andr = tmp_path / "and.txt"
    andr.write_text("3/14/24, 2:05 PM - Ana: precio?\n3/14/24, 2:06 PM - Ana añadió a Luis\n3/15/24, 9:00 AM - "
                    "Luis: 65\n", encoding="utf-8")
    lec2 = leer(andr)
    assert lec2.meta["orden_fecha"] == "mdy"
    assert [(m.fecha, m.autor) for m in lec2.mensajes] == [("2024-03-14 14:05", "Ana"), ("2024-03-15 09:00", "Luis")]


def test_orden_dia_mes_seguro():
    assert detectar_orden([(13, 1, 2026), (2, 2, 2026)]) == ("dmy", False)
    assert detectar_orden([(1, 13, 2026)]) == ("mdy", False)
    # Ambiguo: gana el orden con fechas crecientes (05/01 -> 06/01 -> 01/02 solo crece como dia/mes).
    assert detectar_orden([(5, 1, 2026), (6, 1, 2026), (1, 2, 2026)]) == ("dmy", True)
    assert detectar_orden([(1, 5, 2026), (1, 6, 2026), (2, 1, 2026)]) == ("mdy", True)
    with pytest.raises(IngestaError):
        detectar_orden([(13, 1, 2026), (1, 13, 2026)])
    with pytest.raises(IngestaError):
        detectar_orden([(1, 13, 2026)], fijado="dmy")


def test_whatsapp_zip(tmp_path):
    z = tmp_path / "WhatsApp Chat.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("_chat.txt", "[05/03/2024, 14:02:11] Ana: hola\n")
        zf.writestr("IMG-001.jpg", b"\xff\xd8")
    lec = leer(z)
    assert lec.formato == "whatsapp" and lec.mensajes[0].texto == "hola"


def test_sesion_claude_sin_herramientas_ni_sidechains(tmp_path):
    regs = [
        {"type": "user", "sessionId": "s1", "uuid": "u1", "timestamp": "2026-01-18T09:00:00.000Z",
         "message": {"role": "user", "content": "<system-reminder>x</system-reminder>¿Qué base de datos usamos?"}},
        {"type": "assistant", "sessionId": "s1", "uuid": "u2", "timestamp": "2026-01-18T09:01:00.000Z",
         "message": {"content": [{"type": "thinking", "thinking": "..."}, {"type": "text", "text": "SQLite."},
                                 {"type": "tool_use", "id": "t", "name": "Bash", "input": {}}]}},
        {"type": "user", "sessionId": "s1", "uuid": "u3", "timestamp": "2026-01-18T09:02:00.000Z",
         "toolUseResult": {}, "message": {"content": [{"type": "tool_result", "content": "DB_PASSWORD=Secreta_99x"}]}},
        {"type": "user", "sessionId": "s1", "uuid": "u4", "isSidechain": True, "timestamp": "2026-01-18T09:03:00.000Z",
         "message": {"content": "subagente"}},
        {"type": "api-request-route", "sessionId": "s1", "credential": "nunca"},
    ]
    p = tmp_path / "s1.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in regs), encoding="utf-8")
    lec = leer(p)
    assert lec.formato == "claude"
    assert [(m.autor, m.texto) for m in lec.mensajes] == [("usuario", "¿Qué base de datos usamos?"),
                                                          ("asistente", "SQLite.")]
    assert all(m.origen in ("u1", "u2") for m in lec.mensajes)


def test_sesion_codex(tmp_path):
    regs = [
        {"timestamp": "2026-02-01T10:00:00Z", "type": "session_meta", "ordinal": 0,
         "payload": {"id": "abc-123", "cwd": "/proy"}},
        {"timestamp": "2026-02-01T10:00:01Z", "type": "response_item", "ordinal": 1,
         "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "reglas"}]}},
        {"timestamp": "2026-02-01T10:00:02Z", "type": "response_item", "ordinal": 2,
         "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "¿Puerto?"}]}},
        {"timestamp": "2026-02-01T10:00:03Z", "type": "response_item", "ordinal": 3,
         "payload": {"type": "function_call_output", "output": "TOKEN=nada"}},
        {"timestamp": "2026-02-01T10:00:04Z", "type": "response_item", "ordinal": 4,
         "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "8080"}]}},
    ]
    p = tmp_path / "rollout-1.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in regs), encoding="utf-8")
    lec = leer(p)
    assert lec.formato == "codex" and lec.meta["sesion"] == "abc-123"
    assert [(m.autor, m.texto, m.origen) for m in lec.mensajes] == [("usuario", "¿Puerto?", "abc-123:2"),
                                                                    ("asistente", "8080", "abc-123:4")]


def test_correo_mbox_con_hilos_citas_y_firmas(tmp_path):
    p = tmp_path / "buzon.mbox"
    mb = mailbox.mbox(str(p))
    from email.message import EmailMessage
    for i, (asunto, cuerpo, padre) in enumerate([
        ("Plazos", "El plazo es de 48 horas.\n-- \nElena\nJefa de compras", None),
        ("Re: Plazos", "Recibido.\n\nEl 22/01/2026 Elena escribió:\n> El plazo es de 48 horas.", 0),
    ]):
        m = EmailMessage()
        m["From"] = "Elena Ríos <elena@cliente.example>"
        m["Subject"] = asunto
        m["Date"] = f"Thu, 2{2 + i} Jan 2026 10:00:00 +0100"
        m["Message-ID"] = f"<m{i}@x.example>"
        if padre is not None:
            m["In-Reply-To"] = f"<m{padre}@x.example>"
            m["References"] = f"<m{padre}@x.example>"
        m.set_content(cuerpo)
        mb.add(m)
    mb.close()
    lec = leer(p)
    assert lec.formato == "correo"
    assert [m.texto for m in lec.mensajes] == ["El plazo es de 48 horas.", "Recibido."]
    assert {m.hilo for m in lec.mensajes} == {"m0@x.example"}
    assert lec.mensajes[0].autor == "Elena Ríos" and lec.mensajes[1].asunto == "Plazos"
    eml = tmp_path / "uno.eml"
    eml.write_bytes(mailbox.mbox(str(p)).get_bytes(0))
    assert leer(eml).mensajes[0].texto == "El plazo es de 48 horas."


def test_texto_con_autor_y_fecha(tmp_path):
    p = tmp_path / "actas.md"
    p.write_text("# Actas\n\n## Reunión 2026-01-07\nAutor: Marta\nReunión los lunes.\n\nSegunda línea.\n"
                 "Autor: Jorge (2026-01-08 10:30)\nApuntado.\n", encoding="utf-8")
    lec = leer(p)
    assert [(m.fecha, m.autor, m.texto) for m in lec.mensajes] == [
        ("2026-01-07 00:00", "Marta", "Reunión los lunes.\n\nSegunda línea."), ("2026-01-08 10:30", "Jorge", "Apuntado.")]
    sin = tmp_path / "suelto.txt"
    sin.write_text("Autor: Ana\nHola\n", encoding="utf-8")
    with pytest.raises(IngestaError, match="--fecha"):
        leer(sin)
    assert leer(sin, fecha_defecto="2026-03-01").mensajes[0].fecha == "2026-03-01 00:00"


# --------------------------------------------------------------------------- registro y lotes
def test_analizar_no_escribe_nada(proyecto, tmp_path):
    antes = sorted(p.relative_to(proyecto).as_posix() for p in proyecto.rglob("*"))
    inf = flujo.analizar(proyecto, chat_basico(tmp_path))
    assert inf["formato"] == "whatsapp" and inf["mensajes"] == 7 and inf["ruido"] == 1 and inf["nuevos"] == 7
    assert inf["sensibles"]["tapados"] == {"clave": 1, "dni": 1, "iban": 1, "pin": 1}
    assert inf["sensibles"]["conservados"] == {"telefono": 1}
    assert sorted(p.relative_to(proyecto).as_posix() for p in proyecto.rglob("*")) == antes


def test_preparar_es_incremental_e_idempotente(proyecto, tmp_path):
    chat = chat_basico(tmp_path)
    inf = flujo.preparar(proyecto, chat)
    assert inf["nuevos"] == 7 and len(inf["lotes"]) == 1
    otra = flujo.preparar(proyecto, chat)
    assert otra["nuevos"] == 0 and otra["lotes"] == [] and otra["ya_vistos"] == 7
    with open(chat, "a", encoding="utf-8") as fh:
        fh.write(wa([("20/05/2026 08:00", "Ana", "Nuevo horario: de 7:00 a 14:00")]))
    tercera = flujo.preparar(proyecto, chat)
    assert tercera["nuevos"] == 1 and len(tercera["lotes"]) == 1
    ent = cargar_entrada(proyecto, tercera["lotes"][0])
    assert [m["texto"] for m in ent["mensajes"]] == ["Nuevo horario: de 7:00 a 14:00"]
    assert ent["contexto"] == []  # la conversacion anterior acabo hace dias: no es contexto


def test_lotes_y_disco_sin_secretos(proyecto, tmp_path):
    flujo.preparar(proyecto, chat_basico(tmp_path), guardar_transcripcion=True)
    disco = todo_el_disco(proyecto)
    for s in (b"Perro2024", b"4512", IBAN.encode(), b"12345678Z"):
        assert s not in disco
    assert b"612 345 678" in disco  # el telefono se conserva por defecto
    trans = proyecto / "memoria" / "documentos" / "ingesta" / "chat" / "2026-01.md"
    assert "[CLAVE]" in trans.read_text(encoding="utf-8")


def test_reexport_con_otro_orden_de_fecha_aborta(proyecto, tmp_path):
    def mdy(lineas):  # el mismo chat exportado desde un movil en ingles (mes/dia)
        return "".join(f"{f[3:5]}/{f[:2]}/2026, {f.split()[1]} - {a}: {t}\n" for f, a, t in lineas)

    lineas = [(f"{d:02d}/01/2026 10:{i:02d}", "Ana", f"mensaje {i}") for i, d in enumerate(range(1, 25), 1)]
    p = tmp_path / "grupo.txt"
    p.write_text(wa(lineas), encoding="utf-8")
    flujo.preparar(proyecto, p)
    p.write_text(mdy(lineas), encoding="utf-8")
    with pytest.raises(IngestaError, match="dmy y este export es mdy"):
        flujo.preparar(proyecto, p)
    # Fechas ambiguas (todos los dias <= 12): el orden no se delata solo; lo frena la huella sin dia.
    ambiguas = [(f"{d:02d}/{1 + d % 3:02d}/2026 10:{d:02d}", "Ana", f"aviso {d}") for d in range(1, 13)]
    ambiguas.sort(key=lambda x: (x[0][3:5], x[0][:2]))
    q = tmp_path / "ambiguo.txt"
    q.write_text(wa(ambiguas), encoding="utf-8")
    assert flujo.preparar(proyecto, q)["nuevos"] == 12
    q.write_text(mdy(ambiguas), encoding="utf-8")
    with pytest.raises(IngestaError, match="orden dia/mes cambiado"):
        flujo.preparar(proyecto, q)
    assert flujo.estado(proyecto)["fuentes"][0]["mensajes"] == 12


def test_sin_llm_guarda_solo_transcripcion(proyecto, tmp_path):
    inf = flujo.preparar(proyecto, chat_basico(tmp_path), modo="sin-llm")
    assert inf["lotes"] == [] and len(inf["transcripcion"]) == 2
    texto = (proyecto / inf["transcripcion"][1]).read_text(encoding="utf-8")
    assert "## 2026-05-15 conversacion de las 10:00" in texto and "[PIN]" in texto
    assert flujo.preparar(proyecto, chat_basico(tmp_path), modo="sin-llm")["transcripcion"] == []


# --------------------------------------------------------------------------- validador
def _msgs(*textos, fecha="2026-05-15 10:00"):
    return {f"m{i}": {"id": f"m{i}", "fecha": fecha, "autor": "Luis", "texto": t} for i, t in enumerate(textos)}


def test_validador_rechaza_cifras_inventadas_y_normaliza_importes():
    msgs = _msgs("Desde hoy subimos el urgente a 65 euros", "el palé a 1.500,00 €")
    ok, _ = validar_hecho(hecho("65 €", "2026-05-15", "m0"), msgs)
    assert ok and ok["desde"] == "2026-05-15"
    assert validar_hecho(hecho("70 €", "2026-05-15", "m0"), msgs) == (None, "cifra que no esta en los mensajes citados: 70")
    assert validar_hecho(hecho("65 $", "2026-05-15", "m0"), msgs)[0] is None
    assert validar_hecho(hecho("1500 €", "2026-05-15", "m1"), msgs)[0] is not None
    assert cifras_cubiertas("14:00 y 4.000 cajas", "de 2:00 pm no; 14:00 y 4000 cajas") == []


def test_validador_fechas_y_tiempo_relativo():
    msgs = _msgs("Mañana subimos el urgente a 65 €", fecha="2026-05-11 18:00")
    assert validar_hecho(hecho("65 €", "2026-05-12", "m0"), msgs)[0] is not None  # "mañana" del 11 = 12
    assert "desde" in validar_hecho(hecho("65 €", "2026-06-30", "m0"), msgs)[1]
    malo = hecho("65 €", "2026-05-12", "m0", texto="Desde mañana la tarifa es 65 €.")
    assert "tiempo relativo" in validar_hecho(malo, msgs)[1]
    fecha_mala = hecho("65 €", "2026-05-12", "m0", texto="El 3 de junio de 2026 la tarifa es 65 €.")
    assert "fecha" in validar_hecho(fecha_mala, msgs)[1]


def test_validador_citas_secretos_y_campos():
    msgs = _msgs("la clave del wifi es [CLAVE]")
    assert "no estan en el lote" in validar_hecho(hecho("x", "2026-05-15", "m9"), msgs)[1]
    assert "no cita" in validar_hecho(dict(hecho("x", "2026-05-15", "m0"), msgs=[]), msgs)[1]
    secreto = hecho("Perro2024", "2026-05-15", "m0", texto="La contraseña del wifi es Perro2024.")
    assert "politica" in validar_hecho(secreto, msgs)[1] or "cifra" in validar_hecho(secreto, msgs)[1]
    assert validar_hecho(hecho("[CLAVE]", "2026-05-15", "m0", texto="El wifi tiene clave [CLAVE].", tipo="dato"),
                         msgs)[0] is not None
    assert "tipo" in validar_hecho(hecho("x", "2026-05-15", "m0", tipo="rumor"), msgs)[1]


def test_responde_a_acotado_y_sin_relativos():
    largas = [f"¿pregunta número {i} sobre la tarifa del urgente?" for i in range(10)]
    ra = responde_a(largas + ["¿cuánto cuesta hoy?"], ["precio urgente"])
    assert len(ra) <= 200 and "hoy" not in ra and ra.startswith("¿pregunta número 0")


# --------------------------------------------------------------------------- aplicar / deshacer
def preparar_y_ids(proyecto, tmp_path):
    inf = flujo.preparar(proyecto, chat_basico(tmp_path))
    lote = inf["lotes"][0]
    return lote, ids_por_texto(proyecto, lote)


def test_contradiccion_enero_mayo_y_aplicar_idempotente(proyecto, tmp_path, motor):
    lote, ids = preparar_y_ids(proyecto, tmp_path)
    resultado(proyecto, lote, [
        hecho("50 €", "2026-01-10", buscar_id(ids, "50 euros")),
        hecho("65 €", "2026-05-15", buscar_id(ids, "65 €"), preguntas=["precio del envío urgente"]),
        hecho("70 €", "2026-05-15", buscar_id(ids, "65 €")),
    ])
    inf = escribir.aplicar(proyecto, lote)
    assert inf["nuevos"] == 2 and [r["indice"] for r in inf["rechazos"]] == [2]
    texto = (proyecto / "memoria" / "notas" / "tarifas-de-envio.md").read_text(encoding="utf-8")
    vigente, historial = texto.split("## Historial de cambios")
    cuerpo = vigente.split("\n---\n", 1)[1]  # fuente_sha puede contener "50"
    assert "65 €" in cuerpo and "50" not in cuerpo
    assert "2026-01-10 a 2026-05-15 (enero, febrero, marzo, abril, mayo de 2026): 50 €." in historial
    assert "Responde a: ¿Sigue igual el precio del urgente? | precio del envío urgente" in vigente
    assert "confirmada: 2026-05-15" in texto and "fuente: ingesta chat" in texto
    decs = {d["id"]: d for d in motor.load_decisions(proyecto)}
    activas = [d for d in decs.values() if d["status"] == "active"]
    assert [(d["date"], d["decision"]) for d in activas] == [("2026-05-15", "La tarifa del envío urgente es 65 €.")]
    assert decs[activas[0]["supersedes"]]["date"] == "2026-01-10"
    antes = foto(proyecto)
    jsonl = (proyecto / "memoria" / "decisiones.jsonl").read_bytes()
    otra = escribir.aplicar(proyecto, lote)
    assert otra["ya_aplicado"] and foto(proyecto) == antes
    assert (proyecto / "memoria" / "decisiones.jsonl").read_bytes() == jsonl
    assert "65" in motor.ask(proyecto, "¿cuánto cuesta el envío urgente?")["texto"]
    assert not [a for a in motor.lint_project(proyecto, fast=True) if "clave" in a or "relativas" in a]


def test_export_antiguo_despues_no_resucita_el_valor_viejo(proyecto, tmp_path):
    lote, ids = preparar_y_ids(proyecto, tmp_path)
    resultado(proyecto, lote, [hecho("65 €", "2026-05-15", buscar_id(ids, "65 €"))])
    escribir.aplicar(proyecto, lote)
    viejo = tmp_path / "viejo.txt"
    viejo.write_text(wa([("10/01/2026 09:05", "Luis", "La tarifa del urgente es 50 euros")]), encoding="utf-8")
    lote2 = flujo.preparar(proyecto, viejo)["lotes"][0]
    resultado(proyecto, lote2, [hecho("50 €", "2026-01-10", next(iter(ids_por_texto(proyecto, lote2).values())))])
    inf = escribir.aplicar(proyecto, lote2)
    assert inf["decisiones_creadas"] == []  # anterior a la vigente: solo historial
    vigente = (proyecto / "memoria" / "notas" / "tarifas-de-envio.md").read_text(encoding="utf-8").split("## Historial")[0]
    cuerpo = vigente.split("\n---\n", 1)[1]
    assert "65 €" in cuerpo and "50" not in cuerpo


def test_misma_fecha_dos_valores_verifica_y_retirada(proyecto, tmp_path):
    p = tmp_path / "prov.txt"
    p.write_text(wa([
        ("03/02/2026 10:00", "Ana", "Cambiamos el proveedor de cajas a Embalajes Delta"),
        ("03/02/2026 10:01", "Luis", "Yo tenía apuntado Cartonajes Sur"),
        ("05/02/2026 09:00", "Ana", "Al final no cambiamos a Embalajes Delta"),
    ]), encoding="utf-8")
    lote = flujo.preparar(proyecto, p)["lotes"][0]
    ids = ids_por_texto(proyecto, lote)
    base = {"tema": "Proveedores", "entidad": "cajas", "atributo": "proveedor", "tipo": "dato"}
    resultado(proyecto, lote, [
        dict(base, valor="Embalajes Delta", texto="Las cajas se compran a Embalajes Delta.", desde="2026-02-03",
             msgs=[buscar_id(ids, "Cambiamos")]),
        dict(base, valor="Cartonajes Sur", texto="Las cajas se compran a Cartonajes Sur.", desde="2026-02-03",
             msgs=[buscar_id(ids, "apuntado")]),
    ])
    escribir.aplicar(proyecto, lote)
    texto = (proyecto / "memoria" / "notas" / "proveedores.md").read_text(encoding="utf-8")
    assert "[VERIFICA] Hay 2 valores distintos con la misma fecha (2026-02-03)" in texto
    escribir.deshacer(proyecto, lote)
    resultado(proyecto, lote, [
        dict(base, valor="Embalajes Delta", texto="Las cajas se compran a Embalajes Delta.", desde="2026-02-03",
             msgs=[buscar_id(ids, "Cambiamos")]),
        dict(base, valor="Embalajes Delta", texto="Se anula el cambio a Embalajes Delta.", desde="2026-02-05",
             msgs=[buscar_id(ids, "Al final")], retirada=True),
    ])
    escribir.aplicar(proyecto, lote)
    texto = (proyecto / "memoria" / "notas" / "proveedores.md").read_text(encoding="utf-8")
    assert "Sin valor vigente: se anulo el 2026-02-05." in texto and "(anulado el 2026-02-05)" in texto


def test_deshacer_restaura_exacto_y_permite_reaplicar(proyecto, tmp_path, motor):
    nota(proyecto, "otra.md", "# Otra\n\nNada que ver.")
    (proyecto / "memoria" / "notas" / "MEMORY.md").write_text("# Indice\n- [Otra](otra.md)\n", encoding="utf-8")
    antes = foto(proyecto)
    estado_antes = {d["id"]: d["status"] for d in motor.load_decisions(proyecto)}
    lote, ids = preparar_y_ids(proyecto, tmp_path)
    resultado(proyecto, lote, [hecho("50 €", "2026-01-10", buscar_id(ids, "50 euros")),
                               hecho("65 €", "2026-05-15", buscar_id(ids, "65 €"))])
    inf = escribir.aplicar(proyecto, lote)
    assert len(inf["decisiones_creadas"]) == 2 and foto(proyecto) != antes
    des = escribir.deshacer(proyecto, lote)
    assert des["conflictos"] == [] and sorted(des["decisiones_anuladas"]) == sorted(inf["decisiones_creadas"])
    assert foto(proyecto) == antes
    assert {d["id"]: d["status"] for d in motor.load_decisions(proyecto) if d["status"] == "active"} == \
        {k: v for k, v in estado_antes.items() if v == "active"}
    with pytest.raises(IngestaError, match="no esta aplicado"):
        escribir.deshacer(proyecto, lote)
    otra = escribir.aplicar(proyecto, lote)
    assert otra["nuevos"] == 2 and len(otra["decisiones_creadas"]) == 2
    activas = [d for d in motor.load_decisions(proyecto) if d["status"] == "active"]
    assert [d["decision"] for d in activas] == ["La tarifa del envío urgente es 65 €."]


def test_nota_a_mano_nunca_se_pisa(proyecto, tmp_path):
    nota(proyecto, "tarifas-de-envio.md", "# Tarifas\n\nEscrita a mano.")
    lote, ids = preparar_y_ids(proyecto, tmp_path)
    resultado(proyecto, lote, [hecho("65 €", "2026-05-15", buscar_id(ids, "65 €"))])
    escribir.aplicar(proyecto, lote)
    notas = proyecto / "memoria" / "notas"
    assert "Escrita a mano." in (notas / "tarifas-de-envio.md").read_text(encoding="utf-8")
    generada = notas / "tarifas-de-envio-ingesta.md"
    assert "65 €" in generada.read_text(encoding="utf-8")
    # Si alguien edita la nota generada, un lote posterior no la pisa: deja la propuesta en conflictos.
    generada.write_text(generada.read_text(encoding="utf-8") + "\nNota del usuario.\n", encoding="utf-8")
    p2 = tmp_path / "mas.txt"
    p2.write_text(wa([("20/06/2026 10:00", "Luis", "El urgente pasa a 70 €")]), encoding="utf-8")
    lote2 = flujo.preparar(proyecto, p2)["lotes"][0]
    resultado(proyecto, lote2, [hecho("70 €", "2026-06-20", next(iter(ids_por_texto(proyecto, lote2).values())))])
    inf = escribir.aplicar(proyecto, lote2)
    assert inf["conflictos"] == ["memoria/notas/tarifas-de-envio-ingesta.md"]
    assert "Nota del usuario." in generada.read_text(encoding="utf-8")
    assert (proyecto / "memoria" / ".mem" / "ingesta" / "conflictos" / "tarifas-de-envio-ingesta.md").is_file()


def test_aplicar_dry_run_y_resultado_distinto(proyecto, tmp_path):
    lote, ids = preparar_y_ids(proyecto, tmp_path)
    resultado(proyecto, lote, [hecho("65 €", "2026-05-15", buscar_id(ids, "65 €"))])
    antes = foto(proyecto)
    inf = escribir.aplicar(proyecto, lote, dry_run=True)
    assert inf["archivos"] and foto(proyecto) == antes
    assert not (proyecto / "memoria" / ".mem" / "ingesta" / "lotes" / lote / "manifiesto.json").exists()
    escribir.aplicar(proyecto, lote)
    resultado(proyecto, lote, [hecho("50 €", "2026-01-10", buscar_id(ids, "50 euros"))])
    with pytest.raises(IngestaError, match="deshazlo"):
        escribir.aplicar(proyecto, lote)


# --------------------------------------------------------------------------- consolidar
def test_consolidar_revisar_confirmar_y_fusionar(proyecto):
    nota(proyecto, "vieja.md", "# Ruta norte\n\nLa ruta norte la lleva Marta desde abril, con salida a las 7:00.",
         confirmada="2026-01-02")
    nota(proyecto, "dup-a.md", "# Proveedor de cajas\n\nLas cajas de carton se compran a Cartonajes Sur en Sevilla.")
    nota(proyecto, "dup-b.md", "# Cajas\n\nLas cajas de carton se compran a Cartonajes Sur en Sevilla capital.")
    inf = flujo.consolidar(proyecto, hoy=date(2026, 12, 10))
    assert inf["revisar"] == ["vieja.md"] and inf["duplicados"][0]["a"] == "dup-a.md"
    assert inf["lotes_creados"] == []
    prep = flujo.consolidar(proyecto, preparar_lotes=True, hoy=date(2026, 12, 10))
    lote = prep["lotes_creados"][-1]
    assert lote.startswith("consolidar-")
    ent = cargar_entrada(proyecto, lote)
    assert {m["id"] for m in ent["mensajes"]} == {"nota:vieja.md", "nota:dup-a.md", "nota:dup-b.md"}
    # Una segunda preparacion no repite el lote mientras este pendiente.
    assert flujo.consolidar(proyecto, preparar_lotes=True, hoy=date(2026, 12, 10))["lotes_creados"] == []
    res = {"lote": lote, "confirmar": ["vieja.md"], "fusionar": [{"conservar": "dup-a.md", "sustituye": ["dup-b.md"]}],
           "hechos": [{"tema": "Rutas", "entidad": "ruta norte", "atributo": "responsable", "valor": "Marta",
                       "texto": "La ruta norte la lleva Marta, con salida a las 7:00.", "msgs": ["nota:vieja.md"],
                       "tipo": "dato"}]}
    p = proyecto / "res.json"
    p.write_text(json.dumps(res), encoding="utf-8")
    out = flujo.consolidar(proyecto, aplicar=str(p))
    assert out["rechazos"] == [] and out["nuevos"] == 1
    notas = proyecto / "memoria" / "notas"
    assert f"confirmada: {date.today().isoformat()}" in (notas / "vieja.md").read_text(encoding="utf-8")
    assert "sustituye: [[dup-b]]" in (notas / "dup-a.md").read_text(encoding="utf-8")
    assert "Marta" in (notas / "rutas.md").read_text(encoding="utf-8")
    escribir.deshacer(proyecto, lote)
    assert "confirmada: 2026-01-02" in (notas / "vieja.md").read_text(encoding="utf-8")
    assert "sustituye" not in (notas / "dup-a.md").read_text(encoding="utf-8")


def test_consolidar_hidrata_sesiones_de_claude(proyecto, entorno_aislado):
    carpeta = flujo.carpeta_claude(proyecto.resolve())
    carpeta.mkdir(parents=True)
    regs = [{"type": "user", "sessionId": "ses-1", "uuid": "u1", "timestamp": "2026-12-01T10:00:00Z",
             "message": {"content": "Usamos PostgreSQL y la contraseña de la base es Pg_Secreta99"}},
            {"type": "assistant", "sessionId": "ses-1", "uuid": "u2", "timestamp": "2026-12-01T10:01:00Z",
             "message": {"content": [{"type": "text", "text": "Apuntado: PostgreSQL."}]}}]
    (carpeta / "ses-1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in regs), encoding="utf-8")
    inf = flujo.consolidar(proyecto)
    assert [s["nuevos"] for s in inf["sesiones"]] == [2] and inf["lotes_creados"] == []
    prep = flujo.consolidar(proyecto, preparar_lotes=True)
    assert prep["lotes_creados"] == ["claude-ses-1-0001"]
    assert b"Pg_Secreta99" not in todo_el_disco(proyecto)
    assert flujo.consolidar(proyecto, preparar_lotes=True)["lotes_creados"] == []
    viejo = time.time() - 40 * 86400
    os.utime(carpeta / "ses-1.jsonl", (viejo, viejo))
    assert flujo.consolidar(proyecto)["sesiones"] == []


def test_disparo_configurable_manual_por_defecto(proyecto):
    assert config_ingesta(proyecto)["modo"] == "manual"
    assert flujo.consolidar(proyecto, disparo="cierre")["omitido"]
    cfg_p = proyecto / "memoria" / ".mem-config.json"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    cfg["ingesta"] = {"modo": "umbral", "umbral": 2}
    cfg_p.write_text(json.dumps(cfg), encoding="utf-8")
    out = flujo.consolidar(proyecto, disparo="umbral")
    assert out["omitido"] and "umbral 2" in out["motivo"]
    cfg["ingesta"] = {"modo": "siempre"}
    cfg_p.write_text(json.dumps(cfg), encoding="utf-8")
    with pytest.raises(IngestaError, match="ingesta.modo"):
        config_ingesta(proyecto)


# --------------------------------------------------------------------------- motor
def test_add_decision_fecha_explicita_y_anular_reactivar(proyecto, motor):
    a = motor.add_decision(proyecto, "Tarifa", "50 €", fecha="2026-01-10", reindex=False)
    b = motor.add_decision(proyecto, "Tarifa", "65 €", supersedes=a["id"], fecha="2026-05-15", reindex=False)
    assert (a["date"], b["date"]) == ("2026-01-10", "2026-05-15")
    with pytest.raises(motor.DecisionError):
        motor.add_decision(proyecto, "Tarifa", "x", fecha="15/05/2026", reindex=False)
    assert motor.anular_decisiones(proyecto, [b["id"]], "prueba", reindex=False) == [b["id"]]
    estado = {d["id"]: d["status"] for d in motor.load_decisions(proyecto)}
    assert estado == {a["id"]: "active", b["id"]: "overturned"}
    assert motor.anular_decisiones(proyecto, [b["id"]], "otra vez", reindex=False) == []
    assert motor.anular_decisiones(proyecto, [b["id"]], "deshacer", reindex=False, revertir=True) == [b["id"]]
    estado = {d["id"]: d["status"] for d in motor.load_decisions(proyecto)}
    assert estado == {a["id"]: "overturned", b["id"]: "active"}


def test_anular_en_medio_de_una_cadena_reengancha_y_revertir_restaura(proyecto, motor):
    d1 = motor.add_decision(proyecto, "Precio", "100 €", reindex=False)
    d2 = motor.add_decision(proyecto, "Precio", "120 €", supersedes=d1["id"], reindex=False)
    d3 = motor.add_decision(proyecto, "Precio", "150 €", supersedes=d2["id"], reindex=False)

    def activas():
        return [d["id"] for d in motor.load_decisions(proyecto) if d["status"] == "active"]

    motor.anular_decisiones(proyecto, [d2["id"]], "medio", reindex=False)
    assert activas() == [d3["id"]]  # la sucesora se reengancha a la anterior: no revive la de 100
    motor.anular_decisiones(proyecto, [d3["id"]], "ultima", reindex=False)
    assert activas() == [d1["id"]]
    motor.anular_decisiones(proyecto, [d3["id"], d2["id"]], "deshacer", reindex=False, revertir=True)
    assert activas() == [d3["id"]]
    por_id = {d["id"]: d for d in motor.load_decisions(proyecto)}
    assert por_id[d3["id"]]["supersedes"] == d2["id"] and por_id[d2["id"]]["supersedes"] == d1["id"]


def test_regresiones_de_la_revision(proyecto, tmp_path, motor):
    # Un historico escrito a mano con el nombre que usaria la ingesta no se borra.
    nota(proyecto, "tarifas-de-envio-historico.md", "# Historico a mano\n\nNo tocar.")
    lote, ids = preparar_y_ids(proyecto, tmp_path)
    msg65 = buscar_id(ids, "65 €")
    malos = [hecho("65 €", "2026-05-15", msg65, retirada="false"),
             hecho("65 €", "2026-05-15", msg65, entidad="urgente desde 2019-03-01")]
    resultado(proyecto, lote, malos + [hecho("65 €", "2026-05-15", msg65)])
    inf = escribir.aplicar(proyecto, lote)
    assert [r["indice"] for r in inf["rechazos"]] == [0, 1]
    assert "No tocar." in (proyecto / "memoria" / "notas" / "tarifas-de-envio-historico.md").read_text(encoding="utf-8")
    # Otro lote afirma el mismo hecho: deshacer el primero no quita la decision.
    p2 = tmp_path / "eco.txt"
    p2.write_text(wa([("15/05/2026 10:02", "Luis", "Desde hoy subimos el urgente a 65 €")]), encoding="utf-8")
    lote2 = flujo.preparar(proyecto, p2)["lotes"][0]
    resultado(proyecto, lote2, [hecho("65 €", "2026-05-15", next(iter(ids_por_texto(proyecto, lote2).values())))])
    escribir.aplicar(proyecto, lote2)
    escribir.deshacer(proyecto, lote)
    assert [d["decision"] for d in motor.load_decisions(proyecto) if d["status"] == "active"] == \
        ["La tarifa del envío urgente es 65 €."]
    assert "65 €" in (proyecto / "memoria" / "notas" / "tarifas-de-envio.md").read_text(encoding="utf-8")


def test_deshacer_fuera_de_orden_no_resucita_decisiones(proyecto, tmp_path, motor):
    lote, ids = preparar_y_ids(proyecto, tmp_path)
    resultado(proyecto, lote, [hecho("65 €", "2026-05-15", buscar_id(ids, "65 €"))])
    escribir.aplicar(proyecto, lote)
    p2 = tmp_path / "retira.txt"
    p2.write_text(wa([("20/05/2026 09:00", "Luis", "Al final no, lo de 65 € se anula")]), encoding="utf-8")
    lote2 = flujo.preparar(proyecto, p2)["lotes"][0]
    resultado(proyecto, lote2, [hecho("65 €", "2026-05-20", next(iter(ids_por_texto(proyecto, lote2).values())),
                                      texto="Se anula la tarifa de 65 €.", retirada=True)])
    assert len(escribir.aplicar(proyecto, lote2)["decisiones_anuladas"]) == 1
    escribir.deshacer(proyecto, lote)
    escribir.deshacer(proyecto, lote2)
    assert [d for d in motor.load_decisions(proyecto) if d["status"] == "active"] == []


def test_resultado_con_tipos_raros_y_asunto_limpio(proyecto, tmp_path):
    lote, _ = preparar_y_ids(proyecto, tmp_path)
    for malo in ({"lote": lote, "hechos": 5}, {"lote": lote, "confirmar": [{}]}, {"lote": lote, "fusionar": ["x"]}):
        p = proyecto / "malo.json"
        p.write_text(json.dumps(malo), encoding="utf-8")
        with pytest.raises(IngestaError):
            escribir.aplicar(proyecto, str(p))
    (proyecto / "roto.json").write_text("{no es json", encoding="utf-8")
    with pytest.raises(IngestaError, match="JSON"):
        escribir.aplicar(proyecto, str(proyecto / "roto.json"))
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"] = "612 345 678 <a@b.example>"
    m["Subject"] = "Tu contraseña es Hunter2!x"
    m["Date"] = "Thu, 22 Jan 2026 10:00:00 +0100"
    m["Message-ID"] = "<z@x.example>"
    m.set_content("IBAN es91 2100 0418 4502 0005 1332")
    eml = tmp_path / "c.eml"
    eml.write_bytes(m.as_bytes())
    otro = crear_proyecto(tmp_path, "otro")
    inf = flujo.preparar(otro, eml, anonimizar_pii=True, guardar_transcripcion=True)
    disco = todo_el_disco(otro)
    assert b"Hunter2" not in disco and b"612 345 678" not in disco and b"es91" not in disco
    msg = cargar_entrada(otro, inf["lotes"][0])["mensajes"][0]
    assert msg["asunto"] == "Tu contraseña es [CLAVE]" and msg["autor"] == "[TEL-1]"


# --------------------------------------------------------------------------- CLI
def _cli(*args, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(RAIZ / "certeza.py"), *args], capture_output=True, text=True,
                          encoding="utf-8", cwd=cwd, env=dict(os.environ, PYTHONIOENCODING="utf-8"))


def test_cli_ingerir_y_consolidar(proyecto, tmp_path):
    chat = chat_basico(tmp_path)
    r = _cli("ingerir", "analizar", str(chat), "--carpeta", str(proyecto), "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["nuevos"] == 7
    r = _cli("ingerir", "preparar", str(chat), "--carpeta", str(proyecto))
    assert r.returncode == 0 and "lote chat-0001" in r.stdout and "Perro2024" not in r.stdout
    r = _cli("ingerir", "estado", "--carpeta", str(proyecto))
    assert "Disparo: manual" in r.stdout and "chat-0001: pendiente" in r.stdout
    r = _cli("ingerir", "aplicar", "chat-0001", "--carpeta", str(proyecto))
    assert r.returncode == 1 and "resultado.json" in r.stderr
    r = _cli("ingerir", "preparar", str(chat), "--carpeta", str(proyecto), "--anonimizar-pii", "--conservar-pii")
    assert r.returncode == 1 and "contrarios" in r.stderr
    r = _cli("consolidar", "--carpeta", str(proyecto))
    assert r.returncode == 0 and "Disparo: manual" in r.stdout
    r = _cli("ingerir", "estado", "--carpeta", str(tmp_path / "no-existe"))
    assert r.returncode == 1 and "memoria/" in r.stderr
