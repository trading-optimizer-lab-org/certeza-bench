"""Piezas compartidas del repositorio maestro: motor, registro de proyectos e id remoto.

- `cargar_motor()` importa plantilla/mem.py (fuente de confianza) una sola vez.
- `proyectos.json` (por maquina, en ~/.certeza) se lee y escribe con candado del sistema y sustitucion atomica.
- Cada proyecto tiene un id remoto unico y valido como tag de Git, distinto del nombre visible,
  guardado en memoria/.mem-config.json y en proyectos.json.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
PLANTILLA = RAIZ / "plantilla"
PLANTILLA_MEM = PLANTILLA / "mem.py"

RID_NUEVO_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
RID_LEGADO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_-]{0,62}[A-Za-z0-9])?$")
MARCADORES_CODIGO = {
    "package.json", "pyproject.toml", "requirements.txt", "Cargo.toml",
    "go.mod", "pom.xml", "Makefile", "tsconfig.json", "pytest.ini",
}

_MOTOR = None


class RegistroError(RuntimeError):
    pass


class ColisionError(RegistroError):
    pass


def cargar_motor():
    """Importa el motor maestro (nunca el mem.py descargado de un proyecto)."""
    global _MOTOR
    if _MOTOR is None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("certeza_motor", PLANTILLA_MEM)
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        sys.modules["certeza_motor"] = mod
        spec.loader.exec_module(mod)
        _MOTOR = mod
    return _MOTOR


def ruta_registro() -> Path:
    """proyectos.json es estado de esta maquina (rutas absolutas): vive en ~/.certeza, fuera del repo.
    CERTEZA_PROYECTOS manda. La primera vez se copia el antiguo del repositorio si existe."""
    if os.environ.get("CERTEZA_PROYECTOS"):
        return Path(os.environ["CERTEZA_PROYECTOS"])
    nueva = Path.home() / ".certeza" / "proyectos.json"
    vieja = RAIZ / "proyectos.json"
    if not nueva.exists() and vieja.is_file():
        import secrets

        nueva.parent.mkdir(parents=True, exist_ok=True)
        tmp = nueva.with_name(f".proyectos.{secrets.token_hex(4)}.tmp")
        tmp.write_bytes(vieja.read_bytes())
        try:
            os.link(tmp, nueva)  # no pisa un registro que otro proceso acabe de crear
        except FileExistsError:
            pass
        except OSError:
            if not nueva.exists():
                os.replace(tmp, nueva)
        finally:
            tmp.unlink(missing_ok=True)
    return nueva


def _leer_texto_registro(path: Path) -> str:
    """Lee UTF-8/UTF-16 de proyectos.json sin importar el motor completo de 545 KB."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    raise ValueError(f"{path} no esta en UTF-8 valido")


def cargar_proyectos() -> list[dict]:
    path = ruta_registro()
    if not path.exists():
        return []
    try:
        data = json.loads(_leer_texto_registro(path))
    except (OSError, ValueError) as exc:  # JSON roto o bytes que no son texto
        raise RegistroError(f"{path} no es JSON valido: {exc}") from exc
    if not isinstance(data, list):
        raise RegistroError(f"{path} debe ser una lista de proyectos")
    return data


def _candado_registro():
    m = cargar_motor()
    path = ruta_registro()
    return m.FileLock(path.with_name(path.name + ".lock"), timeout=30)


def actualizar_registro(fn) -> list[dict]:
    """Lee, transforma y guarda proyectos.json bajo candado y de forma atomica."""
    m = cargar_motor()
    with _candado_registro():
        lista = cargar_proyectos()
        nueva = fn([dict(p) for p in lista])
        if nueva != lista:
            m.write_atomic(ruta_registro(), json.dumps(nueva, ensure_ascii=False, indent=2) + "\n")
        return nueva


def detectar_tipo(carpeta: Path) -> str:
    if not carpeta.exists():
        return "general"
    nombres = {p.name for p in carpeta.iterdir()}
    if nombres & MARCADORES_CODIGO:
        return "codigo"
    if any(p.suffix in {".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs"} for p in carpeta.glob("*")):
        return "codigo"
    return "general"


def _misma_ruta(a: str | Path, b: Path) -> bool:
    try:
        return Path(a).resolve() == b.resolve()
    except OSError:
        return False


def registrar(carpeta: Path, tipo: str = "auto") -> dict:
    carpeta = carpeta.resolve()
    resultado: dict = {}

    def fn(lista):
        from datetime import date

        for item in lista:
            if _misma_ruta(item["ruta"], carpeta):
                if tipo != "auto":
                    item["tipo"] = tipo
                resultado.update(item)
                return lista
        nuevo = {
            "nombre": carpeta.name,
            "ruta": str(carpeta),
            "tipo": detectar_tipo(carpeta) if tipo == "auto" else tipo,
            "anadido": date.today().isoformat(),
        }
        resultado.update(nuevo)
        return lista + [nuevo]

    actualizar_registro(fn)
    return resultado


# ---------------------------------------------------------------------
# Id remoto
# ---------------------------------------------------------------------
def slug(nombre: str) -> str:
    import unicodedata

    base = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode("ascii").lower()
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    return base[:40].strip("-") or "proyecto"


def nuevo_remote_id(nombre: str) -> str:
    import secrets

    return f"{slug(nombre)}-{secrets.token_hex(3)}"


def es_remote_id_valido(rid: str) -> bool:
    if not isinstance(rid, str) or ".." in rid or rid.endswith(".lock"):
        return False
    return bool(RID_NUEVO_RE.match(rid) or RID_LEGADO_RE.match(rid))


def _config_path(carpeta: Path) -> Path:
    return carpeta / "memoria" / ".mem-config.json"


def leer_config(carpeta: Path) -> dict:
    p = _config_path(carpeta)
    if not p.exists():
        return {}
    try:
        # Misma lectura que el motor (UTF-8 con o sin BOM o UTF-16 con BOM): si el motor la entiende, aqui tambien.
        data = json.loads(cargar_motor().read_text(p))
    except ValueError as exc:
        raise RegistroError(f"{p} no es JSON valido: {exc}") from exc
    return data if isinstance(data, dict) else {}


def remote_id_de(carpeta: Path) -> str:
    rid = leer_config(carpeta.resolve()).get("remote_id") or ""
    return rid if es_remote_id_valido(rid) else ""


def _estado_legado(carpeta: Path) -> bool:
    """True si la carpeta se sincronizo con el formato antiguo (nombre de carpeta como id)."""
    p = carpeta / "memoria" / ".mem" / "nube-sync.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("version") != 2 and bool(data.get("last_remote_snap"))


def asignar_remote_id(carpeta: Path, preferido: str = "", nuevo: bool = False, legado: str = "") -> str:
    """Asigna (o confirma) el id remoto y lo persiste en la config y en proyectos.json.

    - `preferido`: id concreto (por ejemplo, para enlazar este PC con un proyecto ya subido).
    - `nuevo`: fuerza un id nuevo aunque ya exista uno.
    - `legado`: "estado" adopta el nombre de carpeta si hay estado de sincronizacion antiguo;
      "forzar" lo adopta siempre (migracion de proyectos ya registrados con el formato antiguo);
      "auto" lo adopta si hay estado antiguo o si la carpeta ya estaba registrada (el formato antiguo
      subia con el nombre del registro). Un proyecto nuevo (montar) recibe siempre un id con sufijo.
    Lanza ColisionError si otra carpeta registrada usa el mismo id.
    """
    m = cargar_motor()
    carpeta = carpeta.resolve()
    if not (carpeta / "memoria").is_dir():
        raise RegistroError(f"{carpeta} no tiene carpeta memoria/")
    elegido: dict = {}

    def fn(lista):
        otros = {p.get("remote_id") for p in lista if p.get("remote_id") and not _misma_ruta(p["ruta"], carpeta)}
        actual = remote_id_de(carpeta)
        if preferido:
            if not es_remote_id_valido(preferido):
                raise RegistroError(f"Id remoto no valido: {preferido!r} (usa letras, numeros y guiones)")
            rid = preferido
        elif actual and not nuevo:
            rid = actual
        elif legado and RID_LEGADO_RE.match(carpeta.name) and (
                legado == "forzar" or _estado_legado(carpeta)
                or (legado == "auto" and any(_misma_ruta(p["ruta"], carpeta) for p in lista))):
            rid = carpeta.name
        else:
            rid = nuevo_remote_id(carpeta.name)
            while rid in otros:
                rid = nuevo_remote_id(carpeta.name)
        if rid in otros:
            raise ColisionError(
                f"El id remoto '{rid}' ya lo usa otra carpeta registrada. "
                "Si es una copia distinta, vincula esta con: certeza.py nube vincular --carpeta <ruta> --nuevo-id"
            )
        elegido["rid"] = rid
        encontrado = False
        for item in lista:
            if _misma_ruta(item["ruta"], carpeta):
                item["remote_id"] = rid
                encontrado = True
        if not encontrado:
            from datetime import date

            lista.append({"nombre": carpeta.name, "ruta": str(carpeta), "tipo": detectar_tipo(carpeta),
                          "anadido": date.today().isoformat(), "remote_id": rid})
        return lista

    actualizar_registro(fn)
    rid = elegido["rid"]
    cfg = leer_config(carpeta)
    if cfg.get("remote_id") != rid:
        cfg["remote_id"] = rid
        m.write_atomic(_config_path(carpeta), json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    return rid


def buscar_proyecto(clave: str) -> dict | None:
    """Busca un proyecto registrado por id remoto o por nombre visible (unico)."""
    lista = cargar_proyectos()
    por_id = [p for p in lista if p.get("remote_id") == clave]
    if por_id:
        return por_id[0]
    por_nombre = [p for p in lista if p.get("nombre") == clave]
    if len(por_nombre) > 1:
        raise ColisionError(f"Hay {len(por_nombre)} proyectos llamados '{clave}'; usa su id remoto")
    return por_nombre[0] if por_nombre else None


def colisiones_registro() -> dict[str, list[str]]:
    vistos: dict[str, list[str]] = {}
    for p in cargar_proyectos():
        if p.get("remote_id"):
            vistos.setdefault(p["remote_id"], []).append(p["ruta"])
    return {rid: rutas for rid, rutas in vistos.items() if len(rutas) > 1}
