"""Registro incremental e idempotente de mensajes ya vistos, por fuente.

memoria/.mem/ingesta/fuentes/<fuente>/
  fuente.json       formato, orden de fecha fijado la primera vez, archivo de origen
  mensajes.sqlite   clave, fecha y lote de cada mensaje (sin texto)
  seudonimos.json   huella -> numero de marcador de datos personales (nunca el valor real)

La clave de un mensaje con id nativo (Claude Code, Codex, correo) sale de ese id. Sin id nativo (WhatsApp, texto)
sale de sha256(fuente | minuto | autor | texto con todo tapado) mas un contador para mensajes identicos en el mismo
minuto (Android no guarda segundos). Asi un re-export de 4.000 + 300 mensajes solo deja 300 nuevos.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from . import IngestaError, dir_ingesta, escribir_json, leer_json, slug
from .formatos import Mensaje
from .limpieza import canonico


def dir_fuente(root: Path, fuente: str) -> Path:
    return dir_ingesta(root) / "fuentes" / fuente


def nombre_fuente(ruta: Path, formato: str, meta: dict) -> str:
    if formato in ("claude", "codex") and meta.get("sesion"):
        return f"{formato}-{slug(meta['sesion'], 12)}"
    return slug(ruta.stem, 40)


def asignar_claves(mensajes: list[Mensaje], fuente: str) -> None:
    """Clave estable de cada mensaje y, sin id nativo, una huella sin el dia (hora, autor y texto) que delata un
    re-export leido con el orden dia/mes cambiado."""
    vistos: dict[str, int] = {}
    for m in mensajes:
        if m.origen:
            base = f"{fuente}|id|{m.origen}"
        else:
            texto = re.sub(r"\s+", " ", canonico(m.texto)).strip().lower()
            base = f"{fuente}|{m.fecha[:16]}|{m.autor.strip().lower()}|{texto}"
            m.extra["sin_dia"] = hashlib.sha256(
                f"{fuente}|{m.fecha[11:16]}|{m.autor.strip().lower()}|{texto}".encode("utf-8")).hexdigest()[:14]
        n = vistos.get(base, 0)
        vistos[base] = n + 1
        m.clave = "m-" + hashlib.sha256(f"{base}|{n}".encode("utf-8")).hexdigest()[:14]


class Registro:
    def __init__(self, root: Path, fuente: str):
        self.root = root
        self.fuente = fuente
        self.dir = dir_fuente(root, fuente)
        self.db = self.dir / "mensajes.sqlite"

    # -- configuracion de la fuente
    def config(self) -> dict:
        return leer_json(self.dir / "fuente.json", {}) or {}

    def guardar_config(self, datos: dict) -> None:
        cfg = self.config()
        cfg.update(datos)
        escribir_json(self.dir / "fuente.json", cfg)

    def seudonimos(self) -> dict:
        return leer_json(self.dir / "seudonimos.json", {}) or {}

    def guardar_seudonimos(self, tabla: dict) -> None:
        escribir_json(self.dir / "seudonimos.json", tabla)

    # -- mensajes
    def _con(self) -> sqlite3.Connection:
        self.dir.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(self.db))
        con.execute("CREATE TABLE IF NOT EXISTS msgs (clave TEXT PRIMARY KEY, fecha TEXT, lote TEXT, sin_dia TEXT)")
        con.execute("CREATE INDEX IF NOT EXISTS msgs_sin_dia ON msgs (sin_dia)")
        return con

    def _en(self, columna: str, valores: list[str]) -> set[str]:
        if not self.db.is_file() or not valores:
            return set()
        out: set[str] = set()
        with closing(self._con()) as con:
            for i in range(0, len(valores), 500):
                trozo = valores[i:i + 500]
                q = f"SELECT {columna} FROM msgs WHERE {columna} IN ({','.join('?' * len(trozo))})"
                out.update(r[0] for r in con.execute(q, trozo))
        return out

    def conocidas(self, claves: list[str]) -> set[str]:
        return self._en("clave", claves)

    def sin_dia_conocidas(self, huellas: list[str]) -> set[str]:
        return self._en("sin_dia", huellas)

    def marcar(self, mensajes: list[Mensaje], lote: str) -> None:
        with closing(self._con()) as con, con:
            con.executemany("INSERT OR IGNORE INTO msgs (clave, fecha, lote, sin_dia) VALUES (?, ?, ?, ?)",
                            [(m.clave, m.fecha, lote, m.extra.get("sin_dia")) for m in mensajes])

    def total(self) -> int:
        if not self.db.is_file():
            return 0
        with closing(self._con()) as con:
            return con.execute("SELECT COUNT(*) FROM msgs").fetchone()[0]

    def rango(self) -> tuple[str, str]:
        if not self.db.is_file():
            return "", ""
        with closing(self._con()) as con:
            a, b = con.execute("SELECT MIN(fecha), MAX(fecha) FROM msgs").fetchone()
            return a or "", b or ""


def delta(reg: Registro, mensajes: list[Mensaje]) -> tuple[list[Mensaje], int]:
    """(mensajes nuevos en orden, cuantos ya estaban). Aborta si el export apenas coincide con lo registrado en el
    mismo tramo de fechas: suele ser un orden dia/mes distinto o un chat equivocado, y duplicaria todo."""
    claves = [m.clave for m in mensajes]
    conocidas = reg.conocidas(claves)
    desde, hasta = reg.rango()
    if desde:
        solapan = [m for m in mensajes if desde <= m.fecha <= hasta]
        if len(solapan) >= 20:
            coinciden = sum(1 for m in solapan if m.clave in conocidas)
            if coinciden < len(solapan) * 0.5:
                raise IngestaError(
                    f"Este export solo coincide en {coinciden} de {len(solapan)} mensajes con lo ya ingerido de "
                    f"'{reg.fuente}' entre {desde[:10]} y {hasta[:10]}. Suele ser otro chat o un orden dia/mes "
                    "distinto; no se ha tocado nada (usa --fuente con otro nombre si es otro chat).")
    nuevos = [m for m in mensajes if m.clave not in conocidas]
    huellas = [m.extra["sin_dia"] for m in nuevos if m.extra.get("sin_dia")]
    if len(huellas) >= 10:
        repetidos = len(reg.sin_dia_conocidas(huellas))
        if repetidos >= len(huellas) * 0.5:
            raise IngestaError(
                f"{repetidos} de {len(huellas)} mensajes 'nuevos' de '{reg.fuente}' ya estaban con la misma hora, "
                "autor y texto pero otro dia: el export parece leido con el orden dia/mes cambiado. No se ha tocado "
                "nada.")
    return nuevos, len(mensajes) - len(nuevos)
