"""Espacios, claves de API y validacion de credenciales.

- El espacio sale solo de la credencial: las peticiones nunca traen rutas ni ids de espacio.
- Claves de API `cz_<id>_<secreto>`: en la base de control solo queda el hash scrypt del secreto (biblioteca
  estandar), con su sal, permiso y espacio. La clave completa solo se ve al crearla.
- Permisos: `lectura`; `escritura` (lo que escribe entra en cuarentena y no toca los archivos de control);
  `confirmar` (escritura mas sacar de la cuarentena lo que escribieron otros) y `admin` (todo, tambien importar
  paquetes que cambian decisiones.jsonl, firmas.jsonl o .mem-config.json). Asi un agente con escritura nunca
  confirma lo suyo: confirma una persona con otra clave.
- Opcional: tokens Bearer JWT de un proveedor OAuth 2.1 externo (Keycloak, Zitadel, Auth0...) si esta PyJWT. certeza
  solo valida el token (emisor, audiencia = este recurso, caducidad, firma); nunca emite tokens.
- `Origin`: si llega y no esta en la lista permitida, 403 (lo exige la especificacion de MCP contra DNS rebinding).
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

PERMISOS = ("lectura", "escritura", "confirmar", "admin")  # de menos a mas
SCOPES = {"certeza:lectura": "lectura", "certeza:escritura": "escritura", "certeza:confirmar": "confirmar",
          "certeza:admin": "admin"}
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}
CACHE_S = 60.0  # una clave ya verificada no repite scrypt en cada peticion durante este tiempo


class SinAcceso(Exception):
    def __init__(self, estado: int, code: str):
        super().__init__(code)
        self.estado = estado
        self.code = code


@dataclass(frozen=True)
class Principal:
    espacio: str
    permiso: str
    origen: str  # "clave" o "jwt"
    sujeto: str = ""

    @property
    def escritura(self) -> bool:
        return self.permiso in ("escritura", "confirmar", "admin")

    @property
    def confirmar(self) -> bool:
        return self.permiso in ("confirmar", "admin")

    @property
    def admin(self) -> bool:
        return self.permiso == "admin"


@dataclass
class ConfigJWT:
    emisor: str = ""
    audiencia: str = ""
    algoritmos: list[str] = field(default_factory=lambda: ["RS256"])
    jwks_url: str = ""
    clave_archivo: str = ""
    claim_espacio: str = "certeza_espacio"

    @property
    def activa(self) -> bool:
        return bool(self.emisor and self.audiencia and (self.jwks_url or self.clave_archivo))


def _hash(secreto: str, sal: bytes) -> str:
    return hashlib.scrypt(secreto.encode("utf-8"), salt=sal, maxmem=64 * 1024 * 1024, **SCRYPT).hex()


class Control:
    """Base de control (`control.sqlite`): espacios, claves y limites por espacio."""

    def __init__(self, raiz_datos: Path):
        self.raiz = Path(raiz_datos)
        self.raiz.mkdir(parents=True, exist_ok=True)
        self.db = self.raiz / "control.sqlite"
        conn = self._conn()
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS espacios (id TEXT PRIMARY KEY, nombre TEXT NOT NULL, creado INTEGER NOT NULL,
                    max_alts INTEGER NOT NULL DEFAULT 2, pares_dia INTEGER NOT NULL DEFAULT 60000,
                    pares_minuto INTEGER NOT NULL DEFAULT 600);
                CREATE TABLE IF NOT EXISTS claves (id TEXT PRIMARY KEY, sal BLOB NOT NULL, hash TEXT NOT NULL,
                    espacio TEXT NOT NULL REFERENCES espacios(id), permiso TEXT NOT NULL, creada INTEGER NOT NULL,
                    revocada INTEGER NOT NULL DEFAULT 0);
            """)
        finally:
            conn.close()
        self._cache: dict[str, tuple[float, Principal]] = {}
        # Claves ya verificadas alguna vez en este proceso (huella SHA-256 de la clave completa -> id). Solo deciden
        # que una clave valida nunca espere por los fallos de otras: la validacion completa se hace igual.
        self._conocidas: dict[str, str] = {}

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db), timeout=15, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    # -- espacios -------------------------------------------------------------
    def crear_espacio(self, nombre: str, max_alts: int = 2, pares_dia: int = 60000, pares_minuto: int = 600) -> str:
        from .almacen import crear_espacio

        eid = str(uuid.uuid4())
        crear_espacio(self.raiz, eid)
        conn = self._conn()
        try:
            conn.execute("INSERT INTO espacios VALUES (?,?,?,?,?,?)",
                         (eid, nombre[:120], int(time.time()), max_alts, pares_dia, pares_minuto))
        finally:
            conn.close()
        return eid

    def espacios(self) -> list[dict]:
        conn = self._conn()
        try:
            cols = ("id", "nombre", "creado", "max_alts", "pares_dia", "pares_minuto")
            return [dict(zip(cols, r)) for r in conn.execute(f"SELECT {', '.join(cols)} FROM espacios ORDER BY creado")]
        finally:
            conn.close()

    def limites(self, espacio: str) -> dict:
        conn = self._conn()
        try:
            row = conn.execute("SELECT max_alts, pares_dia, pares_minuto FROM espacios WHERE id = ?",
                               (espacio,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise SinAcceso(403, "PROJECT_UNKNOWN")
        return {"max_alts": row[0], "pares_dia": row[1], "pares_minuto": row[2]}

    # -- claves ----------------------------------------------------------------
    def crear_clave(self, espacio: str, permiso: str) -> str:
        if permiso not in PERMISOS:
            raise ValueError("permiso debe ser " + ", ".join(PERMISOS))
        self.limites(espacio)  # el espacio existe
        kid = secrets.token_hex(6)
        secreto = secrets.token_urlsafe(32)
        sal = secrets.token_bytes(16)
        conn = self._conn()
        try:
            conn.execute("INSERT INTO claves VALUES (?,?,?,?,?,?,0)",
                         (kid, sal, _hash(secreto, sal), espacio, permiso, int(time.time())))
        finally:
            conn.close()
        return f"cz_{kid}_{secreto}"

    def revocar(self, kid: str) -> bool:
        conn = self._conn()
        try:
            n = conn.execute("UPDATE claves SET revocada = 1 WHERE id = ?", (kid,)).rowcount
        finally:
            conn.close()
        self._cache.clear()
        self._conocidas.clear()
        return bool(n)

    def conocida(self, token: str) -> bool:
        """La clave completa ya se verifico en este proceso (sin scrypt; la revocacion se comprueba al validar)."""
        return hashlib.sha256(token.encode("utf-8")).hexdigest() in self._conocidas

    def cubo(self, token: str) -> str:
        """Contador de fallos de una credencial aun no verificada: `clave:<id>` si el id existe (solo quien sepa ese
        id puede gastarlo), `clave?` para ids que no existen y `jwt` para el resto."""
        if not token.startswith("cz_"):
            return "jwt"
        partes = token.split("_", 2)
        kid = partes[1] if len(partes) == 3 else ""
        if not kid:
            return "clave?"
        conn = self._conn()
        try:
            row = conn.execute("SELECT 1 FROM claves WHERE id = ?", (kid,)).fetchone()
        finally:
            conn.close()
        return f"clave:{kid}" if row else "clave?"

    def validar_clave(self, clave: str) -> Principal:
        partes = clave.split("_", 2)
        if len(partes) != 3 or partes[0] != "cz" or not partes[1] or not partes[2]:
            raise SinAcceso(401, "UNAUTHORIZED")
        huella = hashlib.sha256(clave.encode("utf-8")).hexdigest()
        ahora = time.monotonic()
        en_cache = self._cache.get(huella)
        if en_cache and en_cache[0] > ahora:
            # La cache solo ahorra scrypt: la revocacion (hecha desde otro proceso, la CLI) vale al momento.
            conn = self._conn()
            try:
                row = conn.execute("SELECT revocada FROM claves WHERE id = ?", (partes[1],)).fetchone()
            finally:
                conn.close()
            if row and not row[0]:
                return en_cache[1]
            self._cache.pop(huella, None)
            self._conocidas.pop(huella, None)
            raise SinAcceso(401, "UNAUTHORIZED")
        conn = self._conn()
        try:
            row = conn.execute("SELECT sal, hash, espacio, permiso, revocada FROM claves WHERE id = ?",
                               (partes[1],)).fetchone()
        finally:
            conn.close()
        # Se calcula scrypt aunque la clave no exista: el tiempo de respuesta no dice si el id es valido.
        sal, esperado = (bytes(row[0]), row[1]) if row else (b"\x00" * 16, "0" * 64)
        ok = hmac.compare_digest(_hash(partes[2], sal), esperado)
        if not row or not ok or row[4]:
            raise SinAcceso(401, "UNAUTHORIZED")
        p = Principal(espacio=row[2], permiso=row[3], origen="clave", sujeto=partes[1])
        if len(self._cache) > 10000:
            self._cache.clear()
        if len(self._conocidas) > 100000:
            self._conocidas.clear()
        self._cache[huella] = (ahora + CACHE_S, p)
        self._conocidas[huella] = partes[1]
        return p


class ValidadorJWT:
    """Valida Bearer JWT de un proveedor externo. El espacio sale de un claim y el permiso del scope."""

    def __init__(self, cfg: ConfigJWT):
        import jwt  # PyJWT: extra opcional `certeza-server[jwt]`

        self.jwt = jwt
        self.cfg = cfg
        self.jwks = jwt.PyJWKClient(cfg.jwks_url) if cfg.jwks_url else None
        self.clave = Path(cfg.clave_archivo).read_bytes() if cfg.clave_archivo else None
        simetricos = [a for a in cfg.algoritmos if a.upper().startswith("HS")]
        asimetrica = bool(self.jwks) or (self.clave or b"").lstrip().startswith(b"-----BEGIN")
        if simetricos and (asimetrica or len(simetricos) != len(cfg.algoritmos)):
            # HS256 con una clave publica permitiria firmar tokens con esa clave publica (confusion de algoritmo).
            raise ValueError("JWT: no mezcles algoritmos HS* con claves publicas o JWKS")

    def _clave_sin_red(self, token: str):
        """Clave de firma solo con el JWKS ya descargado: un kid desconocido no provoca otra descarga."""
        kid = self.jwt.get_unverified_header(token).get("kid")
        return next(k.key for k in self.jwks.get_signing_keys() if k.key_id == kid)

    def validar(self, token: str, control: Control, refrescar: bool = True) -> Principal:
        """`refrescar=False` cuando esa IP ya acumula fallos: se valida igual (un token valido entra), pero sin
        volver a descargar el JWKS por cada kid inventado."""
        jwt = self.jwt
        try:
            if self.jwks is None:
                clave = self.clave
            elif refrescar:
                clave = self.jwks.get_signing_key_from_jwt(token).key
            else:
                clave = self._clave_sin_red(token)
            datos = jwt.decode(token, clave, algorithms=self.cfg.algoritmos, audience=self.cfg.audiencia,
                               issuer=self.cfg.emisor, options={"require": ["exp", "iss", "aud"]})
        except Exception:
            raise SinAcceso(401, "UNAUTHORIZED") from None
        espacio = str(datos.get(self.cfg.claim_espacio) or "")
        scopes = str(datos.get("scope") or "").split()
        permisos = {SCOPES[s] for s in scopes if s in SCOPES}
        if not espacio or not permisos:
            raise SinAcceso(403, "FORBIDDEN")
        control.limites(espacio)
        permiso = max(permisos, key=PERMISOS.index)
        return Principal(espacio=espacio, permiso=permiso, origen="jwt", sujeto=str(datos.get("sub") or ""))


def origen_permitido(origen: str | None, permitidos: list[str]) -> bool:
    """Sin cabecera Origin (clientes que no son navegadores) se admite; con ella, solo los de la lista."""
    if not origen:
        return True
    return origen.rstrip("/") in {o.rstrip("/") for o in permitidos}


def red_confiable(entradas: list[str]):
    """Proxies de confianza (`CERTEZA_SERVER_PROXIES_CONFIABLES`): IPs o redes CIDR; otro texto vale tal cual."""
    redes, nombres = [], set()
    for e in entradas:
        try:
            redes.append(ipaddress.ip_network(e.strip(), strict=False))
        except ValueError:
            nombres.add(e.strip())

    def confiable(host: str) -> bool:
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return host in nombres
        return any(ip in red for red in redes if red.version == ip.version)
    return confiable


def ip_cliente(par: str, reenviado: str | None, confiable) -> str:
    """IP real del cliente. `X-Forwarded-For` solo cuenta si quien conecta es un proxy de confianza; entonces vale
    la entrada mas a la derecha que no sea otro proxy de confianza (la que anadio el nuestro, no la que manda el
    cliente). Sin proxies configurados, la del par TCP."""
    if not reenviado or not confiable(par):
        return par
    saltos = [h.strip() for h in reenviado.split(",") if h.strip()]
    for h in reversed(saltos):
        if not confiable(h):
            return h[:64]
    return saltos[0][:64] if saltos else par


def credencial(cabecera: str | None) -> str:
    if not cabecera or not cabecera.lower().startswith("bearer "):
        raise SinAcceso(401, "UNAUTHORIZED")
    return cabecera[7:].strip()


def autenticar(cabecera: str | None, control: Control, jwt: ValidadorJWT | None, refrescar: bool = True) -> Principal:
    token = credencial(cabecera)
    if token.startswith("cz_"):
        return control.validar_clave(token)
    if jwt is not None:
        return jwt.validar(token, control, refrescar)
    raise SinAcceso(401, "UNAUTHORIZED")


def metadatos_recurso(url_publica: str, cfg: ConfigJWT) -> dict:
    """RFC 9728: metadatos del recurso protegido que anuncia el servidor MCP remoto."""
    return {
        "resource": url_publica.rstrip("/") + "/mcp",
        "authorization_servers": [cfg.emisor] if cfg.emisor else [],
        "bearer_methods_supported": ["header"],
        "scopes_supported": sorted(SCOPES),
        "resource_name": "certeza-server",
    }
