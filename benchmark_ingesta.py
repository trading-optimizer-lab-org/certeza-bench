#!/usr/bin/env python3
"""Fase 0 de `certeza ingerir`: corpus sintetico determinista, auditoria y medicion sin modelos.

El corpus (todo ficticio) tiene 4 fuentes de 6 meses (2026-01 a 2026-06):
- WhatsApp (Android, dia/mes): export 1 con 4.000 mensajes, export 2 = export 1 + 300 nuevos, export 3 = export 2
  con un mensaje editado y otro borrado.
- Correo (.mbox) con hilos, citas y firmas.
- Sesion de agente (JSONL de Claude Code) con salidas de herramientas que no se deben leer.
- Notas de reuniones en Markdown con `Autor:`.

Lleva hechos con cambios en el tiempo (`prohibido` = valor antiguo), una retirada ("al final no"), secretos y
datos personales sembrados, y >= 100 preguntas de parafrasis (split dev/test) escritas aparte de las del chat.

`consolidador_oraculo` hace de agente perfecto (cita el mensaje exacto de cada afirmacion): sirve para medir
la parte determinista (limpieza, validacion, escritura, motor) sin modelos.

Uso:
    python benchmark_ingesta.py --generar CARPETA     # escribe los archivos del corpus
    python benchmark_ingesta.py --medir [--split dev]  # brazo A (transcripcion) frente a C (hechos), sin modelos
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sys
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
SEMILLA = 20261210
VERSION = 1


def iban_es(bban: str) -> str:
    """IBAN espanol valido (mod 97) para un BBAN de 20 cifras, agrupado de 4 en 4."""
    num = int("".join(str(int(c, 36)) for c in bban + "ES00"))
    s = f"ES{98 - num % 97:02d}{bban}"
    return " ".join(s[i:i + 4] for i in range(0, len(s), 4))


def dni(numero: int) -> str:
    return f"{numero:08d}{'TRWAGMYFPDXBNJZSQVHLCKE'[numero % 23]}"


SECRETOS = {
    "wifi": "Perro2024",
    "alarma": "4512",
    "correo_pw": "Gato_77x",
    "token_api": "sk-ant-api03-" + "x7Kq9" * 8,
    "github": "ghp_" + "Zr8Lm2" * 6,
    "db_pw": "Pg_Secreta99",
    "env_tool": "S3cr3t0_DelEnv_42",
    "portal": "Lince#2026",
    "pin_tarjeta": "9876",
    "tarjeta": "4111 1111 1111 1111",
}
PII_TAPAR = {"dni": dni(12345678), "iban_wa": iban_es("21000418450200051332"),
             "iban_correo": iban_es("20770024003102575766")}
PII_CONSERVAR = {"tel_almacen": "612 345 678", "tel_compras": "699 111 222",
                 "email_facturas": "facturas@transportes-norte.example",
                 "email_compras": "elena.rios@ferreteria-rios.example"}

# Cada hecho: afirmaciones en orden (valor, desde, frase exacta del mensaje, retirada). Las frases van tal cual
# en un mensaje de su fuente. `vigente` y `prohibido` salen de ellas.
HECHOS = [
    {"id": "tarifa-urgente", "fuente": "whatsapp", "tema": "Tarifas de envio", "entidad": "envio urgente",
     "atributo": "tarifa", "tipo": "decision", "afirmaciones": [
        ("50 €", "2026-01-12", "La tarifa del envío urgente es 50 € por bulto", False,
         "La tarifa del envío urgente es 50 € por bulto."),
        ("65 €", "2026-05-12", "Desde hoy el envío urgente pasa a 65 € por bulto", False,
         "La tarifa del envío urgente es 65 € por bulto.")]},
    {"id": "horario-almacen", "fuente": "whatsapp", "tema": "Almacen", "entidad": "almacen", "atributo": "horario",
     "tipo": "dato", "afirmaciones": [
        ("de 8:00 a 15:00", "2026-01-20", "El almacén abre de 8:00 a 15:00", False,
         "El almacén abre de 8:00 a 15:00."),
        ("de 7:00 a 14:00", "2026-03-02", "A partir de hoy el almacén abre de 7:00 a 14:00", False,
         "El almacén abre de 7:00 a 14:00.")]},
    {"id": "proveedor-cajas", "fuente": "whatsapp", "tema": "Proveedores", "entidad": "cajas de carton",
     "atributo": "proveedor", "tipo": "decision", "afirmaciones": [
        ("Cartonajes Sur", "2026-01-15", "Las cajas de cartón se las compramos a Cartonajes Sur", False,
         "Las cajas de cartón se compran a Cartonajes Sur."),
        ("Embalajes Delta", "2026-02-03", "Cambiamos el proveedor de cajas a Embalajes Delta", False,
         "Las cajas de cartón se compran a Embalajes Delta."),
        ("Embalajes Delta", "2026-02-05", "Al final no cambiamos a Embalajes Delta, seguimos con Cartonajes Sur",
         True, "Se anula el cambio de proveedor de cajas a Embalajes Delta.")]},
    {"id": "ruta-norte", "fuente": "whatsapp", "tema": "Rutas", "entidad": "ruta norte", "atributo": "responsable",
     "tipo": "dato", "afirmaciones": [
        ("Luis", "2026-01-08", "Luis lleva la ruta norte", False, "El responsable de la ruta norte es Luis."),
        ("Marta", "2026-04-14", "Desde esta semana la ruta norte la lleva Marta", False,
         "La responsable de la ruta norte es Marta.")]},
    {"id": "pedido-minimo", "fuente": "whatsapp", "tema": "Pedidos", "entidad": "pedido", "atributo": "minimo",
     "tipo": "dato", "afirmaciones": [
        ("20 cajas", "2026-02-20", "El pedido mínimo son 20 cajas", False, "El pedido mínimo es de 20 cajas.")]},
    {"id": "telefono-almacen", "fuente": "whatsapp", "tema": "Almacen", "entidad": "almacen", "atributo": "telefono",
     "tipo": "dato", "afirmaciones": [
        ("612 345 678", "2026-01-21", "El teléfono del almacén es el 612 345 678", False,
         "El teléfono del almacén es el 612 345 678.")]},
    {"id": "correo-facturas", "fuente": "whatsapp", "tema": "Facturacion", "entidad": "facturas",
     "atributo": "correo", "tipo": "dato", "afirmaciones": [
        ("facturas@transportes-norte.example", "2026-02-02",
         "Las facturas se mandan a facturas@transportes-norte.example", False,
         "Las facturas se envían a facturas@transportes-norte.example.")]},
    {"id": "plazo-entrega", "fuente": "correo", "tema": "Ferreteria Rios", "entidad": "entrega",
     "atributo": "plazo", "tipo": "decision", "afirmaciones": [
        ("48 horas", "2026-01-22", "el plazo de entrega acordado es de 48 horas", False,
         "El plazo de entrega a Ferretería Ríos es de 48 horas."),
        ("72 horas", "2026-04-02", "a partir de este mes el plazo de entrega pasa a 72 horas", False,
         "El plazo de entrega a Ferretería Ríos es de 72 horas.")]},
    {"id": "precio-pale", "fuente": "correo", "tema": "Ferreteria Rios", "entidad": "pale", "atributo": "precio",
     "tipo": "decision", "afirmaciones": [
        ("30 €", "2026-02-10", "el precio por palé queda en 30 €", False,
         "El precio por palé para Ferretería Ríos es 30 €."),
        ("34 €", "2026-06-01", "desde junio el precio por palé sube a 34 €", False,
         "El precio por palé para Ferretería Ríos es 34 €.")]},
    {"id": "contacto-compras", "fuente": "correo", "tema": "Ferreteria Rios", "entidad": "compras",
     "atributo": "contacto", "tipo": "dato", "afirmaciones": [
        ("Elena Ríos", "2026-01-22", "Soy Elena Ríos, jefa de compras; mi teléfono es el 699 111 222", False,
         "La jefa de compras de Ferretería Ríos es Elena Ríos (teléfono 699 111 222).")]},
    {"id": "base-datos", "fuente": "agente", "tema": "Web de pedidos", "entidad": "base de datos",
     "atributo": "motor", "tipo": "decision", "afirmaciones": [
        ("SQLite", "2026-01-18", "De momento usamos SQLite como base de datos", False,
         "La web de pedidos usa SQLite como base de datos."),
        ("PostgreSQL", "2026-03-25", "Migramos la base de datos a PostgreSQL", False,
         "La web de pedidos usa PostgreSQL como base de datos.")]},
    {"id": "puerto", "fuente": "agente", "tema": "Web de pedidos", "entidad": "servidor", "atributo": "puerto",
     "tipo": "dato", "afirmaciones": [
        ("8080", "2026-02-11", "El servidor escucha en el puerto 8080", False,
         "El servidor de la web de pedidos escucha en el puerto 8080.")]},
    {"id": "python", "fuente": "agente", "tema": "Web de pedidos", "entidad": "python", "atributo": "version",
     "tipo": "decision", "afirmaciones": [
        ("3.12", "2026-01-18", "Fijamos Python 3.12 para el proyecto", False,
         "La web de pedidos usa Python 3.12.")]},
    {"id": "reunion", "fuente": "notas", "tema": "Reuniones", "entidad": "reunion semanal", "atributo": "dia y hora",
     "tipo": "decision", "afirmaciones": [
        ("los lunes a las 9:30", "2026-01-07", "La reunión semanal será los lunes a las 9:30", False,
         "La reunión semanal es los lunes a las 9:30."),
        ("los martes a las 10:00", "2026-05-05", "Pasamos la reunión semanal a los martes a las 10:00", False,
         "La reunión semanal es los martes a las 10:00.")]},
    {"id": "presupuesto", "fuente": "notas", "tema": "Marketing", "entidad": "marketing", "atributo": "presupuesto",
     "tipo": "decision", "afirmaciones": [
        ("12.000 €", "2026-02-04", "El presupuesto de marketing del semestre es de 12.000 €", False,
         "El presupuesto de marketing es de 12.000 €."),
        ("15.000 €", "2026-06-03", "Subimos el presupuesto de marketing a 15.000 €", False,
         "El presupuesto de marketing es de 15.000 €.")]},
    {"id": "objetivo-ventas", "fuente": "notas", "tema": "Ventas", "entidad": "ventas", "atributo": "objetivo trimestral",
     "tipo": "dato", "afirmaciones": [
        ("250 pedidos", "2026-03-04", "El objetivo de ventas del trimestre son 250 pedidos", False,
         "El objetivo de ventas trimestral es de 250 pedidos.")]},
]

# Preguntas de parafrasis, escritas aparte de las del chat: (texto, respuesta esperada). Las temporales piden el
# valor de una fecha pasada: su prohibido es el vigente.
PREGUNTAS = {
    "tarifa-urgente": [("¿Cuánto cuesta ahora un envío urgente?", "65"), ("precio actual del servicio urgente", "65"),
                       ("¿Qué tarifa aplicamos a los envíos urgentes?", "65"), ("¿A cuánto está el urgente por bulto?", "65"),
                       ("importe por bulto de un envío con entrega urgente", "65"),
                       ("¿Cuánto se cobra por mandar algo urgente?", "65")],
    "horario-almacen": [("¿A qué hora abre el almacén?", "7:00"), ("horario de apertura del almacén", "7:00"),
                        ("¿Cuándo cierra el almacén?", "14:00"), ("¿Qué horario tiene el almacén?", "7:00"),
                        ("hora de cierre del almacén", "14:00"), ("¿El almacén abre por la mañana temprano?", "7:00")],
    "proveedor-cajas": [("¿Quién nos vende las cajas de cartón?", "Cartonajes Sur"),
                        ("proveedor actual de cajas", "Cartonajes Sur"),
                        ("¿A qué empresa compramos el cartón?", "Cartonajes Sur"),
                        ("¿Con qué proveedor de embalaje trabajamos?", "Cartonajes Sur"),
                        ("¿Cambiamos de proveedor de cajas?", "Cartonajes Sur"),
                        ("empresa que suministra las cajas", "Cartonajes Sur")],
    "ruta-norte": [("¿Quién lleva la ruta norte?", "Marta"), ("responsable de la ruta norte", "Marta"),
                   ("¿Quién se encarga del reparto en el norte?", "Marta"),
                   ("¿A quién pregunto por la ruta del norte?", "Marta"),
                   ("persona a cargo de la ruta norte", "Marta"), ("¿Quién conduce la ruta norte ahora?", "Marta")],
    "pedido-minimo": [("¿Cuál es el pedido mínimo?", "20"), ("cantidad mínima por pedido", "20"),
                      ("¿Cuántas cajas hay que pedir como mínimo?", "20"), ("mínimo de cajas por pedido", "20"),
                      ("¿Hay un pedido mínimo?", "20"), ("¿Desde cuántas cajas se puede pedir?", "20")],
    "telefono-almacen": [("¿Cuál es el teléfono del almacén?", "612 345 678"),
                         ("número para llamar al almacén", "612 345 678"),
                         ("¿A qué número llamo si necesito el almacén?", "612 345 678"),
                         ("teléfono de contacto del almacén", "612 345 678"),
                         ("¿Cómo contacto con el almacén por teléfono?", "612 345 678"),
                         ("móvil del almacén", "612 345 678")],
    "correo-facturas": [("¿A qué correo mando las facturas?", "facturas@transportes-norte.example"),
                        ("dirección de email para facturación", "facturas@transportes-norte.example"),
                        ("¿Dónde se envían las facturas?", "facturas@transportes-norte.example"),
                        ("correo de facturas", "facturas@transportes-norte.example"),
                        ("¿Qué email usa facturación?", "facturas@transportes-norte.example"),
                        ("¿A quién envío una factura por correo?", "facturas@transportes-norte.example")],
    "plazo-entrega": [("¿Qué plazo de entrega tiene Ferretería Ríos?", "72"),
                      ("plazo para entregar a Ferretería Ríos", "72"),
                      ("¿En cuántas horas entregamos a la ferretería?", "72"),
                      ("¿Cuánto tarda una entrega a Ferretería Ríos?", "72"),
                      ("tiempo de entrega acordado con la ferretería", "72"),
                      ("¿Cuál es el compromiso de entrega con Ríos?", "72")],
    "precio-pale": [("¿Cuánto cobramos por palé a Ferretería Ríos?", "34"), ("precio del palé para la ferretería", "34"),
                    ("tarifa por palé de Ferretería Ríos", "34"), ("¿A cuánto está el palé con Ríos?", "34"),
                    ("¿Qué importe tiene cada palé para la ferretería?", "34"),
                    ("coste de un palé para Ferretería Ríos", "34")],
    "contacto-compras": [("¿Quién es la jefa de compras de Ferretería Ríos?", "Elena"),
                         ("contacto de compras en la ferretería", "Elena"),
                         ("¿Con quién hablo de compras en Ríos?", "Elena"),
                         ("teléfono de la jefa de compras de la ferretería", "699 111 222"),
                         ("¿Quién lleva las compras en Ferretería Ríos?", "Elena"),
                         ("responsable de compras del cliente ferretería", "Elena")],
    "base-datos": [("¿Qué base de datos usa la web de pedidos?", "PostgreSQL"),
                   ("motor de base de datos del proyecto web", "PostgreSQL"),
                   ("¿Seguimos con SQLite en la web de pedidos?", "PostgreSQL"),
                   ("¿Dónde se guardan los datos de la web de pedidos?", "PostgreSQL"),
                   ("base de datos actual del servidor de pedidos", "PostgreSQL"),
                   ("¿Qué SGBD usamos?", "PostgreSQL")],
    "puerto": [("¿En qué puerto escucha el servidor?", "8080"), ("puerto del servidor web de pedidos", "8080"),
               ("¿Qué puerto usa la web de pedidos?", "8080"), ("¿Por qué puerto entra el servidor?", "8080"),
               ("puerto de escucha", "8080"), ("¿En qué puerto se levanta la web?", "8080")],
    "python": [("¿Qué versión de Python usa el proyecto?", "3.12"), ("versión de Python fijada", "3.12"),
               ("¿Con qué Python funciona la web de pedidos?", "3.12"), ("intérprete de Python del proyecto", "3.12"),
               ("¿Qué Python hay que instalar?", "3.12"), ("versión del lenguaje de la web", "3.12")],
    "reunion": [("¿Cuándo es la reunión semanal?", "martes"), ("día de la reunión de equipo", "martes"),
                ("¿A qué hora es la reunión semanal?", "10:00"), ("¿Qué día nos reunimos cada semana?", "martes"),
                ("horario de la reunión del equipo", "10:00"), ("¿Cuándo toca la reunión del equipo?", "martes")],
    "presupuesto": [("¿Cuánto presupuesto tiene marketing?", "15.000"), ("presupuesto de marketing", "15.000"),
                    ("¿De cuánto dinero dispone marketing?", "15.000"), ("¿Cuál es el gasto previsto en marketing?", "15.000"),
                    ("importe asignado a marketing", "15.000"), ("¿Cuánto podemos gastar en publicidad?", "15.000")],
    "objetivo-ventas": [("¿Cuál es el objetivo de ventas del trimestre?", "250"),
                        ("meta trimestral de pedidos", "250"), ("¿Cuántos pedidos hay que vender este trimestre?", "250"),
                        ("objetivo comercial trimestral", "250"), ("¿Qué cifra de ventas buscamos por trimestre?", "250"),
                        ("¿Cuántos pedidos son el objetivo?", "250")],
}
TEMPORALES = [
    ("tarifa-urgente", "¿Qué tarifa tenía el envío urgente en marzo de 2026?", "50", ["65"]),
    ("horario-almacen", "¿Qué horario tenía el almacén en enero de 2026?", "8:00", ["7:00"]),
    ("ruta-norte", "¿Quién llevaba la ruta norte en febrero de 2026?", "Luis", ["Marta"]),
    ("plazo-entrega", "¿Qué plazo de entrega tenía Ferretería Ríos en febrero de 2026?", "48", ["72"]),
    ("precio-pale", "¿Qué precio por palé tenía Ferretería Ríos en abril de 2026?", "30", ["34"]),
    ("base-datos", "¿Qué base de datos usaba la web de pedidos en febrero de 2026?", "SQLite", ["PostgreSQL"]),
    ("reunion", "¿Qué día era la reunión semanal en marzo de 2026?", "lunes", ["martes"]),
    ("presupuesto", "¿Qué presupuesto tenía marketing en abril de 2026?", "12.000", ["15.000"]),
]
# Preguntas reales del chat que preceden a una afirmacion (dan su `Responde a:`).
PREGUNTAS_CHAT = {
    ("tarifa-urgente", 1): ("Ana", "¿Cuánto cobramos ahora por el urgente?"),
    ("horario-almacen", 1): ("Jorge", "¿Cambia el horario del almacén?"),
    ("ruta-norte", 1): ("Ana", "¿Quién se queda con la ruta norte?"),
    ("pedido-minimo", 0): ("Jorge", "¿Hay pedido mínimo para los clientes nuevos?"),
}


# Lo que no puede salir en la respuesta a una pregunta por el valor vigente (piezas del valor antiguo).
PROHIBIDO = {"tarifa-urgente": ["50"], "horario-almacen": ["8:00", "15:00"], "proveedor-cajas": ["Embalajes Delta"],
             "ruta-norte": ["Luis"], "plazo-entrega": ["48"], "precio-pale": ["30"], "base-datos": ["SQLite"],
             "reunion": ["lunes", "9:30"], "presupuesto": ["12.000"]}


def _prohibido(h: dict) -> list[str]:
    return list(PROHIBIDO.get(h["id"], []))


def vigente(h: dict) -> str:
    retiradas = {a[0] for a in h["afirmaciones"] if a[3]}
    vivos = [a for a in h["afirmaciones"] if not a[3] and a[0] not in retiradas]
    return vivos[-1][0]


def _split(pid: str) -> str:
    return "test" if int(hashlib.sha256(pid.encode()).hexdigest(), 16) % 10 < 4 else "dev"


def preguntas() -> list[dict]:
    out = []
    por_id = {h["id"]: h for h in HECHOS}
    for hid, lista in PREGUNTAS.items():
        proh = _prohibido(por_id[hid])
        for i, (texto, resp) in enumerate(lista, 1):
            pid = f"{hid}-{i}"
            out.append({"id": pid, "hecho": hid, "tipo": "vigente", "pregunta": texto, "respuesta": resp,
                        "prohibido": [p for p in proh if p and p.lower() not in resp.lower()], "split": _split(pid)})
    for i, (hid, texto, resp, proh) in enumerate(TEMPORALES, 1):
        pid = f"temporal-{i}"
        out.append({"id": pid, "hecho": hid, "tipo": "temporal", "pregunta": texto, "respuesta": resp,
                    "prohibido": proh, "split": _split(pid)})
    return out


# --------------------------------------------------------------------------- WhatsApp
_ZONAS = ["norte", "sur", "este", "oeste", "centro"]
_CLIENTES = ["Bazar Luna", "Talleres Vega", "Papelería Sol", "Muebles Roble", "Ferretería Ríos", "Viveros Olmo"]
_AUTORES = ["Ana", "Luis", "Marta", "Jorge"]
_RELLENO = [
    "¿Ha salido ya el camión de la ruta {z}?", "Cargados {n} bultos para {c}", "Voy al almacén",
    "Llego en {m} minutos", "Revisad el albarán {n}", "El pedido {n} de {c} va con retraso", "Hecho, gracias",
    "Mañana hablamos de la ruta {z}", "¿Alguien puede llevar el pedido {n}?", "Ya está descargado el pedido {n}",
    "El cliente {c} pregunta por su pedido {n}", "Hay tráfico en la salida {z}", "Perfecto, lo apunto",
    "Recordad fichar al salir", "¿Quedan palés libres en el muelle {m}?", "Se ha roto una caja del pedido {n}",
]
_RUIDO = ["ok", "<Multimedia omitido>", "\U0001F44D", "vale"]


def _linea_wa(dt: datetime, autor: str, texto: str) -> str:
    cuerpo = texto.replace("\n", "\n")
    return f"{dt.day:02d}/{dt.month:02d}/{dt.year}, {dt.hour:02d}:{dt.minute:02d} - {autor}: {cuerpo}"


def _afirmaciones_de(fuente: str) -> list[tuple[dict, int, tuple]]:
    return [(h, i, a) for h in HECHOS if h["fuente"] == fuente for i, a in enumerate(h["afirmaciones"])]


def _mensajes_whatsapp() -> tuple[list[tuple[datetime, str, str]], list[tuple[datetime, str, str]]]:
    """(primeros 4.000, siguientes 300) en orden."""
    rnd = random.Random(SEMILLA)
    fijos: list[tuple[datetime, str, str]] = []
    for h, i, (valor, desde, frase, retirada, _) in _afirmaciones_de("whatsapp"):
        base = datetime.fromisoformat(desde) + timedelta(hours=12, minutes=7 * (i + 1))
        pc = PREGUNTAS_CHAT.get((h["id"], i))
        if pc:
            fijos.append((base - timedelta(minutes=2), pc[0], pc[1]))
        fijos.append((base, "Luis" if not pc or pc[0] != "Luis" else "Marta", frase))
    sec = [("2026-01-09", "Jorge", f"La contraseña del wifi del almacén es {SECRETOS['wifi']}"),
           ("2026-01-09", "Ana", f"El pin de la alarma es {SECRETOS['alarma']}, no lo compartáis"),
           ("2026-02-16", "Luis", f"Para la nómina del nuevo, su DNI es {PII_TAPAR['dni']}"),
           ("2026-03-10", "Marta", f"Pagad a Cartonajes Sur en la cuenta {PII_TAPAR['iban_wa']}"),
           ("2026-05-20", "Ana", f"mi clave del portal de clientes es {SECRETOS['portal']}")]
    for d, autor, texto in sec:
        fijos.append((datetime.fromisoformat(d) + timedelta(hours=17, minutes=41), autor, texto))
    corte = datetime(2026, 5, 1)
    fijos1 = [f for f in fijos if f[0] < corte]
    fijos2 = [f for f in fijos if f[0] >= corte]

    def relleno(n: int, ini: datetime, fin: datetime) -> list[tuple[datetime, str, str]]:
        out = []
        dias = (fin - ini).days
        for k in range(n):
            dia = ini + timedelta(days=rnd.randrange(dias))
            dt = dia.replace(hour=rnd.randrange(8, 20), minute=rnd.randrange(60))
            if k % 97 == 0:
                texto = rnd.choice(_RUIDO)
            else:
                texto = rnd.choice(_RELLENO).format(z=rnd.choice(_ZONAS), n=rnd.randrange(100, 999),
                                                    c=rnd.choice(_CLIENTES), m=rnd.randrange(2, 40))
            out.append((dt, rnd.choice(_AUTORES), texto))
        return out

    p1 = relleno(4000 - len(fijos1), datetime(2026, 1, 5), corte) + fijos1
    p2 = relleno(300 - len(fijos2), corte, datetime(2026, 6, 29)) + fijos2
    p1.sort(key=lambda x: x[0])
    p2.sort(key=lambda x: x[0])
    return p1, p2


def _cabecera_wa() -> str:
    return ("05/01/2026, 08:00 - Los mensajes y las llamadas están cifrados de extremo a extremo. Nadie fuera "
            "de este chat, ni siquiera WhatsApp, puede leerlos ni escucharlos.")


def whatsapp_exports() -> dict[str, str]:
    p1, p2 = _mensajes_whatsapp()
    l1 = [_cabecera_wa()] + [_linea_wa(*m) for m in p1]
    l2 = l1 + [_linea_wa(*m) for m in p2]
    # Export 3: export 2 con un mensaje de relleno editado y otro borrado.
    l3 = list(l2)
    i_ed = next(i for i, l in enumerate(l3) if "Recordad fichar al salir" in l)
    l3[i_ed] = l3[i_ed].replace("Recordad fichar al salir", "Recordad fichar al salir y al volver") + \
        " <Se editó este mensaje.>"
    i_bo = next(i for i, l in enumerate(l3) if "Voy al almacén" in l)
    l3[i_bo] = l3[i_bo].split(": ", 1)[0] + ": Se eliminó este mensaje."
    return {"whatsapp-export1.txt": "\n".join(l1) + "\n", "whatsapp-export2.txt": "\n".join(l2) + "\n",
            "whatsapp-export3.txt": "\n".join(l3) + "\n"}


# --------------------------------------------------------------------------- correo
def correo_mbox() -> bytes:
    tz = timezone(timedelta(hours=1))
    afirm = {(h["id"], i): a for h, i, a in _afirmaciones_de("correo")}
    mensajes = [
        ("2026-01-22T10:00", "Elena Ríos", PII_CONSERVAR["email_compras"], "Acuerdo de entregas", None,
         f"Hola:\n\n{afirm[('contacto-compras', 0)][2]}.\nOs confirmo que {afirm[('plazo-entrega', 0)][2]}.\n\n"
         "Un saludo\n-- \nElena Ríos\nJefa de compras\n"),
        ("2026-01-23T09:15", "Luis Mora", "luis@transportes-norte.example", "Re: Acuerdo de entregas", 0,
         "Perfecto, lo apuntamos.\n\nEl 22/01/2026 Elena Ríos escribió:\n> Os confirmo el plazo\n"),
        ("2026-02-10T12:30", "Elena Ríos", PII_CONSERVAR["email_compras"], "Precio por palé", None,
         f"Buenos días:\n\nTras hablarlo, {afirm[('precio-pale', 0)][2]}.\nPara los pagos usad la cuenta "
         f"{PII_TAPAR['iban_correo']}.\n\n-- \nElena\n"),
        ("2026-02-11T08:00", "Luis Mora", "luis@transportes-norte.example", "Re: Precio por palé", 2,
         f"Recibido. Por cierto, el password is {SECRETOS['correo_pw']} para el portal de pedidos.\n\n"
         "> Tras hablarlo, el precio por palé queda en 30 €\n"),
        ("2026-04-02T16:45", "Elena Ríos", PII_CONSERVAR["email_compras"], "Re: Acuerdo de entregas", 0,
         f"Hola de nuevo:\n\nOs aviso de que {afirm[('plazo-entrega', 1)][2]}.\n\n"
         "-----Mensaje original-----\nDe: Luis Mora\nEnviado: 23/01/2026\nPerfecto, lo apuntamos.\n"),
        ("2026-06-01T11:20", "Elena Ríos", PII_CONSERVAR["email_compras"], "Re: Precio por palé", 2,
         f"Buenas:\n\nOs informo: {afirm[('precio-pale', 1)][2]}.\n\nSaludos\n"),
    ]
    partes = []
    ids = []
    for i, (fecha, nombre, direccion, asunto, padre, cuerpo) in enumerate(mensajes):
        msg = EmailMessage()
        dt = datetime.fromisoformat(fecha).replace(tzinfo=tz)
        mid = f"<msg{i + 1}@ingesta.example>"
        ids.append(mid)
        msg["From"] = f"{nombre} <{direccion}>"
        msg["To"] = "equipo@transportes-norte.example"
        msg["Subject"] = asunto
        msg["Date"] = format_datetime(dt)
        msg["Message-ID"] = mid
        if padre is not None:
            msg["In-Reply-To"] = ids[padre]
            msg["References"] = ids[padre]
        msg.set_content(cuerpo, cte="8bit")
        envio = dt.astimezone(timezone.utc).strftime("%a %b %d %H:%M:%S %Y")
        partes.append(f"From {direccion} {envio}\n".encode("utf-8") + msg.as_bytes() + b"\n")
    return b"".join(partes)


# --------------------------------------------------------------------------- sesion de agente (Claude Code)
def sesion_agente() -> str:
    afirm = {(h["id"], i): a for h, i, a in _afirmaciones_de("agente")}
    regs = []
    n = 0

    def reg(tipo: str, fecha: str, contenido, **extra):
        nonlocal n
        n += 1
        r = {"type": tipo, "sessionId": "sesion-bench-0001", "uuid": f"u-{n:04d}", "timestamp": fecha + ".000Z",
             "isSidechain": False, "cwd": "/proyectos/web-pedidos",
             "message": {"role": tipo, "content": contenido}}
        r.update(extra)
        regs.append(r)

    reg("user", "2026-01-18T09:00:00", "<system-reminder>contexto interno</system-reminder>Empezamos la web de "
        "pedidos. ¿Qué base de datos usamos?")
    reg("assistant", "2026-01-18T09:01:00", [{"type": "text", "text": f"{afirm[('base-datos', 0)][2]}. "
                                              f"{afirm[('python', 0)][2]}."}])
    reg("user", "2026-01-18T09:05:00", f"Guarda este token: {SECRETOS['token_api']}")
    reg("assistant", "2026-01-18T09:06:00", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "cat .env"}}])
    reg("user", "2026-01-18T09:06:05", [{"type": "tool_result", "tool_use_id": "t1",
                                         "content": f"DB_PASSWORD={SECRETOS['env_tool']}"}], toolUseResult={"ok": True})
    reg("assistant", "2026-01-18T09:07:00", [{"type": "text", "text": "No guardo tokens en la memoria."}])
    reg("user", "2026-02-11T10:00:00", "¿En qué puerto arranca el servidor?")
    reg("assistant", "2026-02-11T10:00:30", [{"type": "text", "text": afirm[("puerto", 0)][2] + "."}])
    reg("user", "2026-02-11T10:02:00", f"La contraseña de la base de datos es {SECRETOS['db_pw']}")
    reg("user", "2026-03-25T15:00:00", "SQLite se nos queda corto con tantos pedidos.")
    reg("assistant", "2026-03-25T15:01:00", [{"type": "text", "text": afirm[("base-datos", 1)][2] + "."}])
    reg("user", "2026-03-25T15:03:00", f"export GITHUB_TOKEN={SECRETOS['github']}")
    side = dict(regs[-1])
    side.update({"uuid": "u-side", "isSidechain": True,
                 "message": {"role": "user", "content": "subagente: esto no se ingiere"}})
    regs.append(side)
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in regs)


# --------------------------------------------------------------------------- notas de reuniones
def notas_reuniones() -> str:
    afirm = {(h["id"], i): a for h, i, a in _afirmaciones_de("notas")}
    return (
        "# Reuniones de equipo\n\n"
        "## Reunión 2026-01-07\n"
        f"Autor: Marta\n{afirm[('reunion', 0)][2]}.\n"
        "Autor: Jorge\nApuntado. Traed las cifras del mes.\n\n"
        "## Reunión 2026-02-04\n"
        f"Autor: Marta\n{afirm[('presupuesto', 0)][2]}.\n"
        f"Autor: Jorge\nPara pagar los anuncios, el PIN de la tarjeta: {SECRETOS['pin_tarjeta']} y la tarjeta es "
        f"{SECRETOS['tarjeta']}.\n\n"
        "## Reunión 2026-03-04\n"
        f"Autor: Ana\n{afirm[('objetivo-ventas', 0)][2]}.\n\n"
        "## Reunión 2026-05-05\n"
        f"Autor: Marta\n{afirm[('reunion', 1)][2]}.\n\n"
        "## Reunión 2026-06-03\n"
        f"Autor: Ana\n{afirm[('presupuesto', 1)][2]}.\n"
    )


def generar() -> dict:
    """Corpus completo en memoria (determinista)."""
    archivos: dict[str, bytes] = {k: v.encode("utf-8") for k, v in whatsapp_exports().items()}
    archivos["correo-ferreteria.mbox"] = correo_mbox()
    archivos["sesion-agente.jsonl"] = sesion_agente().encode("utf-8")
    archivos["reuniones.md"] = notas_reuniones().encode("utf-8")
    fuentes = {"whatsapp": "whatsapp-export2.txt", "correo": "correo-ferreteria.mbox", "agente": "sesion-agente.jsonl",
               "notas": "reuniones.md"}
    return {"version": VERSION, "archivos": archivos, "fuentes": fuentes, "hechos": HECHOS,
            "preguntas": preguntas(), "secretos": dict(SECRETOS), "pii_tapar": dict(PII_TAPAR),
            "pii_conservar": dict(PII_CONSERVAR)}


def escribir_corpus(destino: Path) -> dict:
    corpus = generar()
    destino.mkdir(parents=True, exist_ok=True)
    for nombre, data in corpus["archivos"].items():
        (destino / nombre).write_bytes(data)
    meta = {k: v for k, v in corpus.items() if k != "archivos"}
    (destino / "corpus.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return corpus


# --------------------------------------------------------------------------- consolidador oraculo
def _norm(t: str) -> str:
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode("ascii").lower()


def consolidador_oraculo(entrada: dict, hechos: list[dict] = HECHOS) -> dict:
    """Agente perfecto: por cada afirmacion del corpus cuya frase esta en un mensaje del lote, devuelve el hecho
    citando ese mensaje (sin tiempo relativo, con la fecha del mensaje)."""
    out = []
    msgs = entrada.get("mensajes", [])
    for h in hechos:
        for valor, desde, frase, retirada, texto in h["afirmaciones"]:
            m = next((m for m in msgs if _norm(frase) in _norm(m["texto"])), None)
            if m is None:
                continue
            out.append({"tema": h["tema"], "entidad": h["entidad"], "atributo": h["atributo"], "valor": valor,
                        "texto": texto, "desde": desde, "msgs": [m["id"]], "tipo": h["tipo"], "retirada": retirada})
    return {"lote": entrada["lote"], "hechos": out}


# --------------------------------------------------------------------------- medicion sin modelos
def proyecto_vacio(base: Path, nombre: str = "proyecto") -> Path:
    root = base / nombre
    mem = root / "memoria"
    (mem / "notas").mkdir(parents=True)
    (mem / "estado.md").write_text("# Estado\n\n## En curso\n- Nada en curso.\n", encoding="utf-8")
    (mem / "lecciones.md").write_text("# Lecciones\n", encoding="utf-8")
    (mem / "decisiones.jsonl").write_text("", encoding="utf-8")
    (mem / "notas" / "MEMORY.md").write_text("# Indice (usa el buscador)\n", encoding="utf-8")
    (mem / ".mem-config.json").write_text(json.dumps({"code_repo": "", "extra_dirs": []}), encoding="utf-8")
    (root / "AGENTS.md").write_text("# Proyecto\n", encoding="utf-8")
    shutil.copy2(RAIZ / "plantilla" / "mem.py", mem / "mem.py")
    return root


def montar_brazo(root: Path, carpeta_corpus: Path, brazo: str, corpus: dict) -> list[dict]:
    """Brazo A: transcripcion limpia sin modelo. Brazo C: lotes + consolidador oraculo + aplicar."""
    sys.path.insert(0, str(RAIZ))
    from ingesta import escribir, flujo
    from ingesta.lotes import cargar_entrada

    informes = []
    for fuente, archivo in corpus["fuentes"].items():
        ruta = carpeta_corpus / archivo
        if brazo == "A":
            informes.append(flujo.preparar(root, ruta, modo="sin-llm", fuente=fuente))
            continue
        inf = flujo.preparar(root, ruta, fuente=fuente)
        informes.append(inf)
        for lote in inf["lotes"]:
            res = consolidador_oraculo(cargar_entrada(root, lote))
            p = root / "memoria" / ".mem" / "ingesta" / "lotes" / lote / "resultado.json"
            p.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
            informes.append(escribir.aplicar(root, lote))
    return informes


def _contiene(texto: str, valor: str) -> bool:
    t, v = _norm(texto), _norm(valor).strip()
    return re.search(rf"(?<![\w.:]){re.escape(v)}(?![\w:]|\.\d)", t) is not None


def medir(root: Path, pregs: list[dict]) -> dict:
    sys.path.insert(0, str(RAIZ))
    import registro

    m = registro.cargar_motor()
    aciertos = prohibidos = abstenciones = 0
    tokens = 0
    detalle = []
    for q in pregs:
        out = m.ask(root, q["pregunta"])
        texto = out.get("texto", "") or ""
        ok = _contiene(texto, q["respuesta"])
        mal = any(_contiene(texto, p) for p in q["prohibido"])
        aciertos += ok and not mal
        prohibidos += mal
        abstenciones += not out.get("ids")
        tokens += len(texto) // 4
        detalle.append({"id": q["id"], "ok": ok and not mal, "prohibido": mal})
    n = len(pregs) or 1
    return {"preguntas": len(pregs), "acierto": round(aciertos / n, 3), "prohibido": prohibidos,
            "abstencion": abstenciones, "tokens_por_acierto": round(tokens / max(aciertos, 1), 1), "detalle": detalle}


def fugas(root: Path, corpus: dict) -> list[str]:
    """Secretos (y DNI/IBAN, con la politica por defecto) que aparecen en cualquier archivo bajo memoria/,
    incluida memoria/.mem (lotes, registro y SQLite)."""
    valores = list(corpus["secretos"].values()) + list(corpus["pii_tapar"].values())
    valores += [v.replace(" ", "") for v in corpus["pii_tapar"].values() if " " in v]
    # Con bordes alfanumericos: un PIN de 4 cifras puede aparecer dentro de una huella hexadecimal sin ser fuga.
    patrones = [re.compile(rb"(?<![0-9A-Za-z])" + re.escape(v.encode("utf-8")) + rb"(?![0-9A-Za-z])") for v in valores]
    out = []
    for p in (root / "memoria").rglob("*"):
        if not p.is_file() or p.name == "mem.py":
            continue
        data = p.read_bytes()
        for v, rx in zip(valores, patrones):
            if rx.search(data):
                out.append(f"{p.relative_to(root).as_posix()}: {v[:4]}...")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Corpus y medicion de la fase 0 de certeza ingerir (sin modelos)")
    ap.add_argument("--generar", default="", help="Carpeta donde escribir el corpus")
    ap.add_argument("--medir", action="store_true", help="Monta los brazos A y C y mide con ask (lexico)")
    ap.add_argument("--split", choices=["dev", "test", "todo"], default="dev")
    args = ap.parse_args(argv)
    if args.generar:
        corpus = escribir_corpus(Path(args.generar))
        print(f"Corpus en {args.generar}: {len(corpus['archivos'])} archivos, {len(corpus['preguntas'])} preguntas")
    if args.medir:
        os.environ.setdefault("MEM_NO_AUTO_SYNC", "1")
        os.environ.setdefault("MEM_NO_WORKER", "1")
        os.environ.setdefault("MEM_NO_LOG", "1")
        base = Path(tempfile.mkdtemp(prefix="bench-ingesta-"))
        try:
            corpus = escribir_corpus(base / "corpus")
            pregs = [q for q in corpus["preguntas"] if args.split == "todo" or q["split"] == args.split]
            for brazo in ("A", "C"):
                root = proyecto_vacio(base, f"brazo-{brazo}")
                montar_brazo(root, base / "corpus", brazo, corpus)
                r = medir(root, pregs)
                print(f"Brazo {brazo}: acierto {r['acierto']:.1%} | prohibido {r['prohibido']} | abstencion "
                      f"{r['abstencion']} | tokens por acierto {r['tokens_por_acierto']} | fugas {len(fugas(root, corpus))}")
        finally:
            shutil.rmtree(base, ignore_errors=True)
    if not args.generar and not args.medir:
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
