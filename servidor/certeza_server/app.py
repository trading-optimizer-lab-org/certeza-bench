"""API REST y MCP por HTTP de certeza-server (un contenedor alojado por uno mismo, 100 a 500 usuarios).

Rutas:
  GET  /salud                      estado (sin credencial)
  POST /v1/ask                     {"q", "alt"?}                       lectura
  POST /v1/expand                  {"id", "q"?}                        lectura
  POST /v1/decide                  {"titulo", "decision", ...}         escritura (entra en cuarentena)
  GET  /v1/notas                   listado de memoria/ con ETag        lectura
  GET  /v1/notas/{ruta}            bytes del archivo + ETag            lectura
  PUT  /v1/notas/{ruta}            bytes del archivo (If-Match)        escritura (notas en cuarentena)
  DELETE /v1/notas/{ruta}          (If-Match)                          escritura
  GET  /v1/decisiones              vigente | sustituida | cuarentena   lectura
  GET  /v1/cuarentena              bandeja de lo que falta confirmar   lectura
  POST /v1/confirmar               {"id"} o {"ruta"}                   confirmar (o admin)
  GET  /v1/exportar                paquete tar.gz de la nube + ETag    lectura
  POST /v1/importar                paquete tar.gz (If-Match exigido)   escritura (archivos de control: admin)
  POST /mcp                        MCP 2026-07-28 y 2025-11-25, sin estado
  GET  /.well-known/oauth-protected-resource[/mcp]   solo con JWT configurado

El espacio sale de la credencial. Cada espacio va siempre al mismo proceso del grupo (sin estado mutable compartido
entre hilos); el bucle de eventos solo autentica, valida, cuenta cuotas y espera.

decisiones.jsonl, firmas.jsonl y .mem-config.json nunca se escriben con PUT ni DELETE (403): las decisiones entran
por /v1/decide y /v1/confirmar. Detras de un proxy con TLS, `CERTEZA_SERVER_PROXIES_CONFIABLES` dice de que IPs se
cree `X-Forwarded-For`; los fallos de credencial se cuentan por (IP real, clave) y una clave valida nunca espera por
los fallos de otra.

ETag: `"sha256:<hex>"` de los bytes de un archivo, o del manifiesto para el espacio entero. Con `If-Match` que no
coincide, 412 REVISION_CONFLICT. Cada peticion autenticada deja una linea en el registro de accesos del espacio
(`auditoria.py`): solo huellas, nunca texto.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import time
from concurrent.futures import BrokenExecutor, Executor, ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from . import auditoria, mcp_http, trabajo
from .acceso import (ConfigJWT, Control, Principal, SinAcceso, ValidadorJWT, autenticar, credencial, ip_cliente,
                     metadatos_recurso, origen_permitido, red_confiable)
from .cuotas import CuotaExcedida, Cuotas, coste_ask
from .motor_ref import VERSION, mcp_tools, motor, paquete, ws

MAX_JSON = 64 * 1024
MAX_ARCHIVO = ws.MAX_BINARIO
MAX_PAQUETE = paquete.MAX_BLOB_BYTES
IMPORTACIONES_A_LA_VEZ = 2
VUELO_ESPACIO = MAX_PAQUETE  # bytes de cuerpos en memoria a la vez por espacio
VUELO_TOTAL = 3 * MAX_PAQUETE  # y en todo el servidor
PLAZO_SUBIDA_S = 300.0
ESTADOS = {
    "UNAUTHORIZED": 401, "FORBIDDEN": 403, "PROJECT_UNKNOWN": 403, "ORIGIN_FORBIDDEN": 403, "NOT_FOUND": 404,
    "KEY_CONFLICT": 409, "INDEX_LIMIT": 413, "TOO_LARGE": 413, "SECRET_BLOCKED": 422, "DATA_INVALID": 422,
    "REVISION_CONFLICT": 412, "PRECONDITION_REQUIRED": 428, "UNSAFE_PATH": 400, "INVALID_ARGUMENT": 400, "ALTS_LIMIT": 400, "QUOTA_DAY": 429, "QUOTA_MINUTE": 429, "WRITE_QUOTA": 429, "TOO_MANY_FAILURES": 429,
    "BUSY": 503, "MODELS_UNAVAILABLE": 503, "TIMEOUT": 504, "INTERNAL": 500,
}
MENSAJES = {
    "UNAUTHORIZED": "falta una credencial valida (Authorization: Bearer).",
    "FORBIDDEN": "la credencial no tiene permiso para esta operacion.",
    "ORIGIN_FORBIDDEN": "origen no permitido.",
    "ALTS_LIMIT": "demasiadas reformulaciones para este espacio.",
    "QUOTA_DAY": "cuota diaria del espacio agotada.",
    "QUOTA_MINUTE": "demasiadas consultas por minuto en este espacio; reintenta en unos segundos.",
    "TOO_LARGE": "cuerpo demasiado grande.",
    "MODELS_UNAVAILABLE": "el servicio de modelos no responde; reintenta.",
    "WRITE_QUOTA": "demasiadas escrituras por minuto en este espacio.",
    "TOO_MANY_FAILURES": "demasiadas credenciales rechazadas desde esta direccion; espera un minuto.",
    "REVISION_CONFLICT": "el contenido cambio en el servidor (If-Match no coincide); vuelve a leerlo y reintenta.",
    "PRECONDITION_REQUIRED": "falta If-Match con el ETag de GET /v1/exportar.",
}
_S = {"type": "string", "minLength": 1}
ESQUEMA_DECIDE = {"type": "object", "additionalProperties": False, "required": ["titulo", "decision"], "properties": {
    "titulo": dict(_S, maxLength=120), "decision": dict(_S, maxLength=800), "motivo": dict(_S, maxLength=400),
    "clave": dict(_S, maxLength=64), "descartado": dict(_S, maxLength=400), "sustituye": dict(_S, maxLength=64),
    "responde_a": dict(_S, maxLength=400), "agente": dict(_S, maxLength=64)}}
ESQUEMA_CONFIRMAR = {"type": "object", "additionalProperties": False, "properties": {
    "id": dict(_S, maxLength=64), "ruta": dict(_S, maxLength=400)}}
TIPOS = {".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8",
         ".csv": "text/csv; charset=utf-8", ".tsv": "text/tab-separated-values; charset=utf-8",
         ".json": "application/json", ".jsonl": "application/x-ndjson",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
CABECERAS_UI = {
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                               "script-src 'self'; connect-src 'self'; frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def identidad(p: Principal) -> str:
    """Quien hace la peticion segun su credencial: `clave:<id>` o `jwt:<sub>` (nunca el secreto)."""
    return f"{p.origen}:{' '.join(str(p.sujeto or '').split())[:160]}"


def si_coincide(valor: str | None) -> list[str] | None:
    """If-Match -> lista de ETags (sin `W/`), o None si no llega. Una cabecera vacia no casa con nada."""
    if valor is None:
        return None
    return [t.strip()[2:] if t.strip().startswith("W/") else t.strip() for t in valor.split(",") if t.strip()]


def _entero(nombre: str, defecto: int) -> int:
    try:
        return int(os.environ.get(nombre, "") or defecto)
    except ValueError:
        return defecto


@dataclass
class Config:
    datos: Path
    procesos: int = 2  # 0 = en este proceso (un hilo): solo para pruebas y desarrollo
    origenes: list[str] = field(default_factory=list)
    url_publica: str = ""
    jwt: ConfigJWT = field(default_factory=ConfigJWT)
    plazo_s: float = 30.0
    proxies: list[str] = field(default_factory=list)  # proxies de confianza para X-Forwarded-For

    @classmethod
    def desde_entorno(cls) -> "Config":
        e = os.environ.get
        return cls(
            datos=Path(e("CERTEZA_SERVER_DATOS", "") or "datos"),
            procesos=_entero("CERTEZA_SERVER_PROCESOS", min(4, max(1, (os.cpu_count() or 2) // 2))),
            origenes=[o.strip() for o in e("CERTEZA_SERVER_ORIGENES", "").split(",") if o.strip()],
            url_publica=e("CERTEZA_SERVER_URL", ""),
            jwt=ConfigJWT(emisor=e("CERTEZA_SERVER_JWT_EMISOR", ""), audiencia=e("CERTEZA_SERVER_JWT_AUDIENCIA", ""),
                          algoritmos=[a.strip() for a in e("CERTEZA_SERVER_JWT_ALGORITMOS", "RS256").split(",") if a],
                          jwks_url=e("CERTEZA_SERVER_JWT_JWKS", ""), clave_archivo=e("CERTEZA_SERVER_JWT_CLAVE", ""),
                          claim_espacio=e("CERTEZA_SERVER_JWT_CLAIM", "certeza_espacio")),
            proxies=[x.strip() for x in e("CERTEZA_SERVER_PROXIES_CONFIABLES", "").split(",") if x.strip()],
        )


class Grupo:
    """N procesos de un solo trabajador; cada espacio va siempre al mismo (hash de su id)."""

    def __init__(self, n: int, raiz: Path):
        self.raiz = str(Path(raiz).resolve())
        self.n = n
        self.ejecutores: list[Executor] = [self._nuevo() for _ in range(max(1, n))]

    def _nuevo(self) -> Executor:
        if self.n <= 0:
            return ThreadPoolExecutor(max_workers=1, thread_name_prefix="certeza-espacio")
        return ProcessPoolExecutor(max_workers=1, initializer=trabajo.iniciar_proceso)

    def indice(self, espacio: str) -> int:
        return int(hashlib.sha256(espacio.encode("utf-8")).hexdigest(), 16) % len(self.ejecutores)

    async def llamar(self, p: Principal, op: str, args: dict, plazo: float) -> dict:
        i = self.indice(p.espacio)
        ex = self.ejecutores[i]
        try:
            fut = asyncio.get_running_loop().run_in_executor(ex, trabajo.operar, self.raiz, p.espacio, op, args,
                                                             p.permiso, identidad(p))
            return await asyncio.wait_for(fut, plazo)
        except asyncio.TimeoutError:
            return {"ok": False, "code": "TIMEOUT"}
        except BrokenExecutor:
            # El proceso murio (falta de memoria, senal): se sustituye; los espacios de ese proceso siguen atendidos.
            if self.ejecutores[i] is ex:
                self.ejecutores[i] = self._nuevo()
                ex.shutdown(wait=False, cancel_futures=True)
            return {"ok": False, "code": "BUSY"}

    def cerrar(self) -> None:
        for ex in self.ejecutores:
            ex.shutdown(wait=False, cancel_futures=True)


def _error(code: str, detalle: str = "", cabeceras: dict | None = None) -> JSONResponse:
    msg = detalle or MENSAJES.get(code) or mcp_tools.ACCIONES.get(code) or mcp_tools.ACCIONES["INTERNAL"]
    return JSONResponse({"error": code, "mensaje": msg}, status_code=ESTADOS.get(code, 500), headers=cabeceras)


class OrigenMiddleware:
    """403 a toda peticion con un Origin no permitido, antes de enrutar (DNS rebinding)."""

    def __init__(self, app, origenes: list[str]):
        self.app = app
        self.origenes = origenes

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            origen = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"origin"), None)
            if not origen_permitido(origen, self.origenes):
                await _error("ORIGIN_FORBIDDEN")(scope, receive, send)
                return
        await self.app(scope, receive, send)


class CabecerasUIMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        ruta = scope["path"] if scope["type"] == "http" else ""
        raiz = scope.get("root_path", "")
        if ruta.startswith(raiz + "/"):
            ruta = ruta.removeprefix(raiz)
        if ruta != "/app" and not ruta.startswith("/app/"):
            await self.app(scope, receive, send)
            return

        async def con_cabeceras(mensaje):
            if mensaje["type"] == "http.response.start":
                MutableHeaders(scope=mensaje).update(CABECERAS_UI)
            await send(mensaje)

        await self.app(scope, receive, con_cabeceras)


def _ruta_ui(raiz: Path, ruta: str) -> Path:
    if any(c in ruta for c in "\\:%\x00") or any(
        not parte or parte.startswith(".") or parte.endswith((".", " ")) for parte in ruta.split("/")
    ):
        raise ValueError("Ruta de UI inválida")
    candidata = (raiz / ruta).resolve()
    if any(parte.startswith(".") for parte in candidata.relative_to(raiz).parts):
        raise ValueError("Ruta de UI oculta")
    return candidata


def _servir_ui(raiz: Path | None, ruta: str) -> Response:
    if raiz is None:
        return _error("NOT_FOUND")
    ruta = ruta.removesuffix("/") if ruta != "/" else ruta
    try:
        destino = _ruta_ui(raiz, ruta or "index.html")
        if ruta not in ("", "index.html"):
            if destino.is_file():
                return FileResponse(destino)
            if ruta.split("/", 1)[0] == "assets" or Path(ruta).suffix or destino.exists():
                return _error("NOT_FOUND")
            destino = _ruta_ui(raiz, "index.html")
        if not destino.is_file():
            return _error("NOT_FOUND")
        indice = destino.read_text(encoding="utf-8")
    except (OSError, RuntimeError, ValueError):
        return _error("NOT_FOUND")
    # Vite usa /assets/ en el HTML compilado con la base por defecto.
    indice = indice.replace('src="/assets/', 'src="/app/assets/').replace('href="/assets/', 'href="/app/assets/')
    return HTMLResponse(indice)


def crear_app(cfg: Config | None = None, ui_dir: str | Path | None = None) -> Starlette:
    cfg = cfg or Config.desde_entorno()
    carpeta_ui = ui_dir if ui_dir is not None else os.environ.get("CERTEZA_SERVER_UI_DIR")
    try:
        raiz_ui = Path(carpeta_ui).resolve(strict=True) if carpeta_ui else None
        if raiz_ui is not None and not raiz_ui.is_dir():
            raiz_ui = None
    except (OSError, RuntimeError, ValueError):
        raiz_ui = None

    async def ui(request: Request) -> Response:
        return await asyncio.to_thread(_servir_ui, raiz_ui, request.path_params.get("ruta", ""))

    control = Control(cfg.datos)
    jwt = ValidadorJWT(cfg.jwt) if cfg.jwt.activa else None
    cuotas = Cuotas()
    estado: dict = {"grupo": None}

    def grupo() -> Grupo:
        if estado["grupo"] is None:
            estado["grupo"] = Grupo(cfg.procesos, cfg.datos)
        return estado["grupo"]

    def cabecera_401() -> dict:
        if jwt is not None and cfg.url_publica:
            url = cfg.url_publica.rstrip("/") + "/.well-known/oauth-protected-resource/mcp"
            return {"WWW-Authenticate": f'Bearer resource_metadata="{url}"'}
        return {"WWW-Authenticate": "Bearer"}

    importando = asyncio.Semaphore(IMPORTACIONES_A_LA_VEZ)
    importando_espacios: set[str] = set()
    vuelo: dict[str, int] = {"": 0}  # espacio -> bytes de cuerpos en memoria ("" = total)
    confiable = red_confiable(cfg.proxies)

    async def principal(request: Request) -> Principal:
        """scrypt (y la descarga de JWKS) en un hilo: nunca bloquean el bucle de eventos.

        Una clave ya verificada en este proceso entra sin mirar contadores. Las demas reservan un intento en su
        cubo (IP real, id de clave) ANTES de calcular scrypt, de forma atomica, y lo devuelven si eran validas: las
        claves inventadas desde la misma IP (o el mismo proxy) gastan su propio cubo, nunca el de una clave real.
        Un JWT con el cubo lleno se valida igual, pero sin descargar otra vez el JWKS."""
        par = request.client.host if request.client else ""
        ip = ip_cliente(par, request.headers.get("x-forwarded-for"), confiable)
        cabecera = request.headers.get("authorization")
        token = credencial(cabecera)
        if control.conocida(token):
            return await asyncio.to_thread(autenticar, cabecera, control, jwt)
        cubo = await asyncio.to_thread(control.cubo, token)
        try:
            cuotas.reservar_intento(ip, cubo)
            reservado = True
        except CuotaExcedida:
            if cubo != "jwt":
                raise
            reservado = False
        try:
            p = await asyncio.to_thread(autenticar, cabecera, control, jwt, reservado)
        except SinAcceso as exc:
            if reservado and exc.estado != 401:
                cuotas.devolver_intento(ip, cubo)
            raise
        if reservado:
            cuotas.devolver_intento(ip, cubo)
        return p

    def reservar_vuelo(request: Request, espacio: str, n: int) -> None:
        if vuelo[""] + n > VUELO_TOTAL or vuelo.get(espacio, 0) + n > VUELO_ESPACIO:
            raise SinAcceso(503, "BUSY")
        vuelo[""] += n
        vuelo[espacio] = vuelo.get(espacio, 0) + n
        previo = getattr(request.state, "vuelo", (espacio, 0))
        request.state.vuelo = (espacio, previo[1] + n)

    def liberar_vuelo(request: Request) -> None:
        espacio, n = getattr(request.state, "vuelo", ("", 0))
        if n:
            vuelo[""] -= n
            vuelo[espacio] = vuelo.get(espacio, 0) - n
            if vuelo[espacio] <= 0 and espacio:
                del vuelo[espacio]
            request.state.vuelo = (espacio, 0)

    async def cuerpo(request: Request, tope: int, espacio: str = "") -> bytes:
        """Lee el cuerpo con tope. Con `espacio`, los bytes cuentan en el tope de bytes en memoria del espacio y
        del servidor antes de acumularse (503 BUSY si no caben); se liberan al terminar la peticion."""
        largo = request.headers.get("content-length")
        if largo and largo.isdigit() and int(largo) > tope:
            raise SinAcceso(413, "TOO_LARGE")
        reservado = 0
        if espacio and largo and largo.isdigit():
            reservado = int(largo)
            reservar_vuelo(request, espacio, reservado)
        datos = bytearray()
        async for trozo in request.stream():
            if espacio and len(datos) + len(trozo) > reservado:
                extra = len(datos) + len(trozo) - reservado
                reservar_vuelo(request, espacio, extra)
                reservado += extra
            datos += trozo
            if len(datos) > tope:
                raise SinAcceso(413, "TOO_LARGE")
        return bytes(datos)

    async def json_de(request: Request) -> dict:
        import json

        try:
            obj = json.loads((await cuerpo(request, MAX_JSON)).decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise SinAcceso(400, "INVALID_ARGUMENT") from None
        if not isinstance(obj, dict):
            raise SinAcceso(400, "INVALID_ARGUMENT")
        request.state.auditoria = obj  # solo su huella llega al registro de accesos
        return obj

    def respuesta(res: dict, ok) -> Response:
        if not res.get("ok"):
            return _error(res.get("code", "INTERNAL"), res.get("detalle", ""))
        return ok(res)

    async def auditar(p: Principal, operacion: str, canal: str, resultado: str, args, inicio: float,
                      cliente: str = "") -> None:
        reg = auditoria.entrada(operacion, canal, identidad(p), resultado, args,
                                (time.perf_counter() - inicio) * 1000, cliente)
        await asyncio.to_thread(auditoria.registrar, cfg.datos, p.espacio, reg)

    def resultado_de(resp: Response) -> str:
        if resp.status_code < 400:
            return "ok"
        try:
            import json

            return str(json.loads(resp.body).get("error") or resp.status_code)
        except (ValueError, AttributeError):
            return "ERROR"

    def con_acceso(escritura: bool = False):
        def deco(fn):
            async def endpoint(request: Request) -> Response:
                inicio = time.perf_counter()
                p = None
                try:
                    p = await principal(request)
                    if escritura and not p.escritura:
                        resp = _error("FORBIDDEN")
                    else:
                        if escritura:
                            cuotas.reservar_escritura(p.espacio)
                        resp = await fn(request, p)
                except SinAcceso as exc:
                    resp = _error(exc.code, cabeceras=cabecera_401() if exc.estado == 401 else None)
                except CuotaExcedida as exc:
                    extra = {"Retry-After": str(exc.reintentar_s)} if exc.reintentar_s else None
                    resp = _error(exc.code, cabeceras=extra)
                finally:
                    liberar_vuelo(request)
                if p is not None:  # sin credencial valida no hay espacio al que apuntarlo
                    args = getattr(request.state, "auditoria", None)
                    if args is None:
                        args = {"ruta": request.path_params.get("ruta", "")}
                    await auditar(p, fn.__name__, "rest", resultado_de(resp), args, inicio)
                return resp
            return endpoint
        return deco

    def reservar_ask(p: Principal, alts: list) -> None:
        limites = control.limites(p.espacio)
        cuotas.comprobar_alts(alts, limites)
        cuotas.reservar(p.espacio, coste_ask(len(alts)), limites)

    # -- REST ---------------------------------------------------------------
    async def salud(request: Request) -> Response:
        return JSONResponse({"ok": True, "version": VERSION, "procesos": cfg.procesos})

    @con_acceso()
    async def ask(request: Request, p: Principal) -> Response:
        datos = await json_de(request)
        esquema = {"type": "object", "additionalProperties": False, "required": ["q"], "properties": {
            "q": dict(_S, maxLength=500),
            "alt": {"type": "array", "items": dict(_S, maxLength=500), "maxItems": int(motor.ASK_MAX_ALTS)}}}
        err = mcp_tools.validar(esquema, datos)
        if err:
            return _error("INVALID_ARGUMENT", err)
        reservar_ask(p, list(datos.get("alt") or []))
        res = await grupo().llamar(p, "ask", datos, cfg.plazo_s)
        return respuesta(res, lambda r: JSONResponse({k: r[k] for k in ("estado", "banda", "ids", "texto")}))

    async def herramienta(p: Principal, nombre: str, args: dict) -> dict:
        res = await grupo().llamar(p, "herramienta", {"nombre": nombre, "args": args}, cfg.plazo_s)
        if res.get("ok") and res.get("isError"):
            code = res["texto"].split(":", 1)[0]
            return {"ok": False, "code": code if code in ESTADOS or code in mcp_tools.ACCIONES else "INTERNAL"}
        return res

    @con_acceso()
    async def expand(request: Request, p: Principal) -> Response:
        datos = await json_de(request)
        err = mcp_tools.validar(mcp_tools.HERRAMIENTAS["expand"][1], datos)
        if err or datos.get("proyecto"):
            return _error("INVALID_ARGUMENT", err or "proyecto no admitido")
        res = await herramienta(p, "expand", datos)
        return respuesta(res, lambda r: JSONResponse({"texto": r["texto"]}))

    @con_acceso(escritura=True)
    async def decide(request: Request, p: Principal) -> Response:
        datos = await json_de(request)
        err = mcp_tools.validar(ESQUEMA_DECIDE, datos)
        if err:
            return _error("INVALID_ARGUMENT", err)
        res = await grupo().llamar(p, "decidir", datos, cfg.plazo_s)
        return respuesta(res, lambda r: JSONResponse({"id": r["id"], "reutilizada": r["reutilizada"],
                                                      "confianza": r["confianza"]}))

    def _rel(request: Request) -> str:
        return "memoria/" + request.path_params["ruta"].strip("/")

    @con_acceso()
    async def listar_notas(request: Request, p: Principal) -> Response:
        res = await grupo().llamar(p, "listar", {}, cfg.plazo_s)
        return respuesta(res, lambda r: JSONResponse({"notas": r["notas"]}))

    @con_acceso()
    async def leer_nota(request: Request, p: Principal) -> Response:
        rel = _rel(request)
        res = await grupo().llamar(p, "leer", {"ruta": rel}, cfg.plazo_s)
        tipo = TIPOS.get("." + rel.rsplit(".", 1)[-1].lower(), "application/octet-stream")
        return respuesta(res, lambda r: Response(r["datos"], media_type=tipo, headers={"ETag": r["etag"]}))

    @con_acceso(escritura=True)
    async def poner_nota(request: Request, p: Principal) -> Response:
        datos = await cuerpo(request, MAX_ARCHIVO, p.espacio)
        rel = _rel(request)
        request.state.auditoria = {"ruta": rel, "datos": datos}
        cond = si_coincide(request.headers.get("if-match"))
        res = await grupo().llamar(p, "guardar", {"cambios": {rel: datos},
                                                  "condiciones": {rel: cond} if cond is not None else {}}, cfg.plazo_s)
        return respuesta(res, lambda r: JSONResponse({"ok": True, "indexados": r["indexados"],
                                                      "etag": r["etags"][rel]}, headers={"ETag": r["etags"][rel]}))

    @con_acceso(escritura=True)
    async def borrar_nota(request: Request, p: Principal) -> Response:
        rel = _rel(request)
        cond = si_coincide(request.headers.get("if-match"))
        res = await grupo().llamar(p, "guardar", {"cambios": {rel: None},
                                                  "condiciones": {rel: cond} if cond is not None else {}}, cfg.plazo_s)
        if res.get("ok") and not res.get("borrados"):
            return _error("NOT_FOUND")
        return respuesta(res, lambda r: JSONResponse({"ok": True}))

    @con_acceso()
    async def decisiones(request: Request, p: Principal) -> Response:
        res = await grupo().llamar(p, "decisiones", {}, cfg.plazo_s)
        return respuesta(res, lambda r: JSONResponse({"decisiones": r["decisiones"]}))

    @con_acceso()
    async def cuarentena(request: Request, p: Principal) -> Response:
        res = await grupo().llamar(p, "cuarentena", {}, cfg.plazo_s)
        return respuesta(res, lambda r: JSONResponse({"decisiones": r["decisiones"], "notas": r["notas"]}))

    @con_acceso(escritura=True)
    async def confirmar(request: Request, p: Principal) -> Response:
        if not p.confirmar:  # quien escribe no confirma: hace falta una clave `confirmar` (una persona) o `admin`
            return _error("FORBIDDEN", "confirmar necesita una clave con permiso confirmar o admin.")
        datos = await json_de(request)
        err = mcp_tools.validar(ESQUEMA_CONFIRMAR, datos)
        if err or len(datos) != 1:
            return _error("INVALID_ARGUMENT", err or "manda solo id (decision) o ruta (nota)")
        args = {"id": datos["id"]} if "id" in datos else {"ruta": "memoria/" + datos["ruta"].strip("/")}
        res = await grupo().llamar(p, "confirmar", args, cfg.plazo_s)
        return respuesta(res, lambda r: JSONResponse({k: v for k, v in r.items() if k != "ok"}))

    @con_acceso()
    async def exportar(request: Request, p: Principal) -> Response:
        res = await grupo().llamar(p, "exportar", {}, cfg.plazo_s)
        return respuesta(res, lambda r: Response(r["datos"], media_type="application/gzip", headers={
            "Content-Disposition": 'attachment; filename="certeza-espacio.tar.gz"', "ETag": r["etag"]}))

    @con_acceso(escritura=True)
    async def importar(request: Request, p: Principal) -> Response:
        cond = si_coincide(request.headers.get("if-match"))
        if cond is None:
            return _error("PRECONDITION_REQUIRED")
        # Cada importacion ocupa hasta 128 MiB: el cupo se toma ANTES de leer el cuerpo, una por espacio y pocas a
        # la vez en todo el servidor. Sin hueco libre, 503 al momento (no se queda esperando con el cuerpo abierto).
        if importando.locked() or p.espacio in importando_espacios:
            return _error("BUSY", cabeceras={"Retry-After": "10"})
        async with importando:
            importando_espacios.add(p.espacio)
            try:
                try:
                    datos = await asyncio.wait_for(cuerpo(request, MAX_PAQUETE, p.espacio), PLAZO_SUBIDA_S)
                except asyncio.TimeoutError:
                    raise SinAcceso(504, "TIMEOUT") from None
                request.state.auditoria = {"datos": datos}
                res = await grupo().llamar(p, "importar", {"datos": datos, "condicion": cond},
                                           max(cfg.plazo_s, 300.0))
            finally:
                importando_espacios.discard(p.espacio)
        return respuesta(res, lambda r: JSONResponse({"ok": True, "archivos": r["archivos"], "etag": r["etag"]},
                                                     headers={"ETag": r["etag"]}))

    # -- MCP ------------------------------------------------------------------
    async def mcp(request: Request) -> Response:
        def jr(r: mcp_http.Respuesta, extra: dict | None = None) -> Response:
            if r.cuerpo is None:
                return Response(status_code=r.estado, headers=extra)
            return JSONResponse(r.cuerpo, status_code=r.estado, headers=extra)

        try:
            p = await principal(request)
            datos = await cuerpo(request, mcp_http.MAX_CUERPO)
        except CuotaExcedida as exc:
            return JSONResponse(mcp_http._error(None, -32600, exc.code), status_code=429,
                                headers={"Retry-After": str(exc.reintentar_s or 60)})
        except SinAcceso as exc:
            cab = cabecera_401() if exc.estado == 401 else None
            return JSONResponse(mcp_http._error(None, -32001 if exc.estado == 401 else -32600, exc.code),
                                status_code=exc.estado, headers=cab)
        cabeceras = {k: request.headers.get(k) for k in ("mcp-protocol-version", "mcp-method", "mcp-name")}
        inmediata, pet = mcp_http.interpretar(datos, cabeceras)
        if inmediata is not None:
            return jr(inmediata)
        directa = mcp_http.despachar_sin_motor(pet, p.escritura)
        if directa is not None:
            return jr(directa)
        nombre, args = pet["params"]["name"], pet["params"].get("arguments", {})
        inicio = time.perf_counter()
        resp = await herramienta_mcp(p, pet, nombre, args)
        texto = resp.cuerpo.get("result", {}).get("content", [{}])[0].get("text", "") if resp.cuerpo else ""
        es_error = bool(resp.cuerpo and resp.cuerpo.get("result", {}).get("isError"))
        await auditar(p, f"mcp:{nombre}", "mcp", texto.split(":", 1)[0].strip() if es_error else "ok", args, inicio,
                      pet.get("cliente", ""))
        return jr(resp)

    async def herramienta_mcp(p: Principal, pet: dict, nombre: str, args: dict) -> mcp_http.Respuesta:
        if nombre in ("ask", "decide"):
            try:
                if nombre == "ask":
                    reservar_ask(p, list(args.get("alt") or []))
                else:
                    cuotas.reservar_escritura(p.espacio)
            except CuotaExcedida as exc:
                return mcp_http.Respuesta(200, mcp_http.texto_herramienta(pet, mcp_tools.texto_error(
                    exc.code, MENSAJES.get(exc.code, "")), True))
            except SinAcceso as exc:
                return mcp_http.Respuesta(200, mcp_http.texto_herramienta(pet, mcp_tools.texto_error(exc.code), True))
        res = await grupo().llamar(p, "herramienta", {"nombre": nombre, "args": args, "cliente": pet.get("cliente", "")},
                                   cfg.plazo_s)
        if res.get("ok"):
            return mcp_http.Respuesta(200, mcp_http.texto_herramienta(pet, res["texto"], bool(res.get("isError"))))
        code = res.get("code", "INTERNAL")
        return mcp_http.Respuesta(200, mcp_http.texto_herramienta(
            pet, mcp_tools.texto_error(code, MENSAJES.get(code, "")), True))

    async def recurso_protegido(request: Request) -> Response:
        if jwt is None:
            return _error("NOT_FOUND")
        base = cfg.url_publica or str(request.base_url)
        return JSONResponse(metadatos_recurso(base, cfg.jwt))

    @asynccontextmanager
    async def ciclo(app):
        yield
        if estado["grupo"] is not None:
            estado["grupo"].cerrar()
            estado["grupo"] = None

    rutas = [
        Route("/app", ui, methods=["GET"]),
        Route("/app/{ruta:path}", ui, methods=["GET"]),
        Route("/salud", salud, methods=["GET"]),
        Route("/v1/ask", ask, methods=["POST"]),
        Route("/v1/expand", expand, methods=["POST"]),
        Route("/v1/decide", decide, methods=["POST"]),
        Route("/v1/notas", listar_notas, methods=["GET"]),
        Route("/v1/notas/{ruta:path}", leer_nota, methods=["GET"]),
        Route("/v1/notas/{ruta:path}", poner_nota, methods=["PUT"]),
        Route("/v1/notas/{ruta:path}", borrar_nota, methods=["DELETE"]),
        Route("/v1/decisiones", decisiones, methods=["GET"]),
        Route("/v1/cuarentena", cuarentena, methods=["GET"]),
        Route("/v1/confirmar", confirmar, methods=["POST"]),
        Route("/v1/exportar", exportar, methods=["GET"]),
        Route("/v1/importar", importar, methods=["POST"]),
        Route("/mcp", mcp, methods=["POST"]),
        Route("/.well-known/oauth-protected-resource", recurso_protegido, methods=["GET"]),
        Route("/.well-known/oauth-protected-resource/mcp", recurso_protegido, methods=["GET"]),
    ]
    app = Starlette(routes=rutas, lifespan=ciclo)
    app.state.control = control
    app.state.cuotas = cuotas
    app.state.config = cfg
    app.add_middleware(OrigenMiddleware, origenes=cfg.origenes)
    app.add_middleware(CabecerasUIMiddleware)
    return app
