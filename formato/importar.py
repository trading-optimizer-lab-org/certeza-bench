"""Importacion de un paquete OAMF v0 en una carpeta de proyecto vacia, sin perdida.

Valida el paquete entero antes de escribir nada, lo escribe en una carpeta temporal dentro del destino y solo al
final la renombra a `memoria/`: o queda la memoria completa o no queda nada. Nunca sobrescribe: si `memoria/` ya
existe con contenido, se rechaza. Cada archivo se escribe con los bytes exactos del paquete (UTF-8), asi que
estado, lecciones, notas (encabezado y cuerpo literal) y decisiones.jsonl salen identicos a los exportados.

Por defecto el contenido de un paquete es ajeno: cada decision y cada nota entra en `confianza: cuarentena`, sin la
`confirmacion` que traiga (se puede falsificar) y con `procedencia.canal = importar`. Solo
`conservar_verificacion=True` (ida y vuelta exacta de una exportacion propia) deja los bytes tal cual. De la
configuracion nunca pasan `capas` ni una privacidad o confianza mas laxas, salvo `confiar_config=True`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from formato.validar import (
    CLAVES_CONFIGURACION, CLAVES_POLITICA_LOCAL, OamfError, cargar, linea_jsonl, problema_ruta, texto_decisiones,
    validar,
)

ARCHIVOS_TEXTO = {"estado": "estado.md", "lecciones": "lecciones.md", "pendientes": "pendientes.md"}


def _comprobar_destino(destino: Path) -> Path:
    if destino.is_symlink():
        raise OamfError(f"El destino es un enlace simbolico: {destino.name}")
    if destino.exists() and not destino.is_dir():
        raise OamfError(f"El destino no es una carpeta: {destino.name}")
    memoria = destino / "memoria"
    if memoria.is_symlink():
        raise OamfError("memoria/ en el destino es un enlace simbolico; no se escribe nada")
    if memoria.exists() and (not memoria.is_dir() or any(memoria.iterdir())):
        raise OamfError("El destino ya tiene una memoria/ con contenido; importa en una carpeta vacia")
    return memoria


def _escribir(base: Path, rel: str, texto: str) -> None:
    destino = base.joinpath(*rel.split("/"))
    destino.parent.mkdir(parents=True, exist_ok=True)
    real = Path(os.path.realpath(destino.parent))
    if real != Path(os.path.realpath(base)) and Path(os.path.realpath(base)) not in real.parents:
        raise OamfError(f"La ruta sale de la memoria: {rel!r}")
    with open(destino, "xb") as f:  # nunca sobrescribe
        f.write(texto.encode("utf-8"))


def _decisiones_en_cuarentena(texto: str) -> str:
    """Cada registro valido pasa a cuarentena, sin `confirmacion` y con canal `importar`. Las lineas que no son un
    registro se conservan tal cual (el motor ya las ignora)."""
    bom = "\ufeff" if texto.startswith("\ufeff") else ""
    out = []
    for linea in texto[len(bom):].split("\n"):
        limpia = linea.strip()
        try:
            rec = json.loads(limpia) if limpia else None
        except json.JSONDecodeError:
            rec = None
        if isinstance(rec, dict) and isinstance(rec.get("id"), str) and rec["id"]:
            rec.pop("confirmacion", None)
            rec["confianza"] = "cuarentena"
            proc = rec.get("procedencia") if isinstance(rec.get("procedencia"), dict) else {}
            rec["procedencia"] = {**proc, "canal": "importar"}
            linea = linea_jsonl(rec) + ("\r" if linea.endswith("\r") else "")
        out.append(linea)
    return bom + "\n".join(out)


def _nota_en_cuarentena(texto: str) -> str:
    """Pone `confianza: cuarentena` en el encabezado (lo crea si falta), conservando BOM, saltos y el cuerpo."""
    bom = "\ufeff" if texto.startswith("\ufeff") else ""
    cuerpo = texto[len(bom):]
    m = re.match(r"(---[ \t]*(\r?\n))(.*?)(?=^---[ \t]*\r?$)", cuerpo, re.S | re.M)
    if not m:
        eol = "\r\n" if "\r\n" in cuerpo else "\n"
        return f"{bom}---{eol}confianza: cuarentena{eol}---{eol}{cuerpo}"
    resto = [ln for ln in m.group(3).splitlines(keepends=True) if not re.match(r"confianza[ \t]*:", ln)]
    return bom + m.group(1) + f"confianza: cuarentena{m.group(2)}" + "".join(resto) + cuerpo[m.end():]


def _config_importada(cfg_paquete: dict, confiar: bool) -> dict:
    cfg = {k: v for k, v in cfg_paquete.items() if k in CLAVES_CONFIGURACION}
    if confiar:
        return cfg
    out = {k: v for k, v in cfg.items() if k not in CLAVES_POLITICA_LOCAL}
    if cfg.get("privacidad") in ("privado", "air-gapped"):  # igual o mas estricta que la de por defecto
        out["privacidad"] = cfg["privacidad"]
    if cfg.get("confianza_agente") == "cuarentena":
        out["confianza_agente"] = "cuarentena"
    return out


def importar_paquete(paquete, destino: Path, *, confiar_config: bool = False,
                     conservar_verificacion: bool = False) -> dict:
    """Importa `paquete` (dict o ruta a .oamf.json) en `destino/memoria/`. Lanza OamfError si el paquete no es
    valido o el destino no esta vacio. Devuelve un resumen con los archivos escritos.
    `conservar_verificacion`: escribe los bytes exactos del paquete, con su confianza y confirmaciones (solo para
    una exportacion propia). `confiar_config`: copia tambien privacidad, capas y confianza_agente tal cual."""
    if not isinstance(paquete, dict):
        paquete = cargar(Path(paquete))
    errores = validar(paquete)
    if errores:
        primero = errores[0]
        raise OamfError(f"Paquete OAMF no valido ({len(errores)} error(es)); el primero: "
                        f"{primero['ruta']}: [{primero['codigo']}] {primero['mensaje']}")
    destino = Path(destino).expanduser().resolve()
    memoria = _comprobar_destino(destino)
    arts = paquete["artefactos"]
    for nota in arts.get("notas", []):  # validar ya lo hizo; se repite justo antes de escribir
        if problema_ruta(nota["ruta"]):
            raise OamfError(f"Ruta de nota no segura: {nota['ruta']!r}")
    destino.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".oamf-importando-", dir=destino))
    escritos: list[str] = []
    try:
        base = tmp / "memoria"
        base.mkdir()
        for clave, nombre in ARCHIVOS_TEXTO.items():
            art = arts.get(clave)
            if art is not None:
                _escribir(base, nombre, art["contenido"])
                escritos.append(nombre)
        if arts.get("decisiones") is not None:
            texto = texto_decisiones(arts["decisiones"])
            _escribir(base, "decisiones.jsonl", texto if conservar_verificacion else _decisiones_en_cuarentena(texto))
            escritos.append("decisiones.jsonl")
        for nota in arts.get("notas", []):
            contenido = nota["contenido"] if conservar_verificacion else _nota_en_cuarentena(nota["contenido"])
            _escribir(base, "notas/" + nota["ruta"], contenido)
            escritos.append("notas/" + nota["ruta"])
        cfg = _config_importada(paquete["proyecto"].get("configuracion") or {}, confiar_config)
        if cfg:
            _escribir(base, ".mem-config.json", json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
            escritos.append(".mem-config.json")
        if memoria.exists():
            memoria.rmdir()  # vacia: comprobado arriba
        base.rename(memoria)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {
        "destino": str(destino),
        "escritos": escritos,
        "decisiones": len((arts.get("decisiones") or {}).get("registros", [])),
        "notas": len(arts.get("notas", [])),
        "filtros": paquete.get("filtros", {}),
        "cuarentena": not conservar_verificacion,
    }
