"""Alta de Google Drive: OAuth2 de aplicacion de escritorio con PKCE y redireccion a 127.0.0.1.

Se abre el navegador con la pagina de permiso de Google; la respuesta llega a un servidor temporal en
127.0.0.1. Sin navegador (o si no llega en el plazo), se pega la direccion completa a la que redirigio
Google (o solo el codigo). Nunca se imprime ningun token.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import secrets
import threading
import time
import urllib.parse
import webbrowser

from .backends import GDRIVE_API, GOOGLE_TOKEN_URL, BackendError, OfflineError, _client, _httpx
from comandos import i18n

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
SCOPE_APPDATA = "https://www.googleapis.com/auth/drive.appdata"
SCOPE_ARCHIVOS = "https://www.googleapis.com/auth/drive.file"  # solo lo que crea certeza


def _exigir_red(accion: str) -> None:
    """Privacidad air-gapped (motor/politica.py): el alta con Google no empieza."""
    from .backends import _politica

    _politica().politica_exigir_red(accion)


def scope_para(root_mode: str) -> str:
    return SCOPE_APPDATA if root_mode != "folder" else SCOPE_ARCHIVOS


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def url_autorizacion(client_id: str, redirect_uri: str, scope: str, challenge: str, state: str) -> str:
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": scope,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "access_type": "offline", "prompt": "consent",
    })


def codigo_de(texto: str, state: str) -> str:
    """Acepta la direccion completa de la redireccion o solo el codigo. Comprueba `state` si viene."""
    texto = (texto or "").strip()
    if not texto:
        raise BackendError(i18n.t("nube.lib.gdrive_sin_codigo"))
    if "=" not in texto and not texto.lower().startswith("http"):
        return texto  # solo el codigo
    q = urllib.parse.parse_qs(urllib.parse.urlparse(texto).query or texto.split("?", 1)[-1])
    if "error" in q:
        raise BackendError(i18n.t("nube.lib.gdrive_sin_permiso", motivo=q['error'][0][:60]))
    if q.get("state", [""])[0] != state:
        raise BackendError(i18n.t("nube.lib.gdrive_state"))
    if not q.get("code"):
        raise BackendError(i18n.t("nube.lib.gdrive_direccion_sin_codigo"))
    return q["code"][0]


def canjear_codigo(code: str, client_id: str, client_secret: str, verifier: str, redirect_uri: str,
                   transport=None, now=time.time) -> dict:
    data = {"grant_type": "authorization_code", "code": code, "client_id": client_id,
            "code_verifier": verifier, "redirect_uri": redirect_uri}
    if client_secret:
        data["client_secret"] = client_secret
    _exigir_red("el canje del codigo de Google")
    with _client(transport, 30.0) as http:
        try:
            r = http.post(GOOGLE_TOKEN_URL, data=data)
        except _httpx().TransportError as exc:
            raise OfflineError(i18n.t("nube.lib.google_sin_conexion", tipo=type(exc).__name__)) from None
        if r.status_code != 200:
            try:
                motivo = str(r.json().get("error") or "")[:60]
            except ValueError:
                motivo = ""
            raise BackendError(i18n.t("nube.lib.gdrive_codigo_rechazado", status=r.status_code, motivo=motivo).rstrip())
        body = r.json()
        if not body.get("refresh_token"):
            raise BackendError(i18n.t("nube.lib.gdrive_sin_refresh"))
        cuenta = ""
        try:
            about = http.get(f"{GDRIVE_API}/about", params={"fields": "user(permissionId)"},
                             headers={"Authorization": f"Bearer {body['access_token']}"})
            if about.status_code == 200:
                cuenta = str((about.json().get("user") or {}).get("permissionId") or "")
        except _httpx().TransportError:
            pass
    return {"refresh_token": body["refresh_token"], "access_token": body.get("access_token", ""),
            "expires_at": now() + float(body.get("expires_in") or 3600), "cuenta_drive": cuenta}


class _Receptor(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if "code" not in q and "error" not in q:  # favicon u otra peticion local: no es la respuesta de Google
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.server.respuesta = f"http://127.0.0.1{self.path}"  # type: ignore[attr-defined]
        cuerpo = i18n.t("nube.lib.gdrive_listo").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, *a):
        pass


def alta_interactiva(client_id: str, client_secret: str = "", root_mode: str = "appDataFolder",
                     abrir_navegador: bool = True, espera_s: float = 180.0, pedir=input, avisar=print,
                     transport=None) -> dict:
    _exigir_red("el alta de Google Drive")  # antes de abrir el navegador o el receptor local
    verifier, challenge = pkce()
    state = secrets.token_urlsafe(16)
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Receptor)
    srv.respuesta = ""  # type: ignore[attr-defined]
    srv.timeout = 0.5
    redirect_uri = f"http://127.0.0.1:{srv.server_address[1]}"
    url = url_autorizacion(client_id, redirect_uri, scope_para(root_mode), challenge, state)
    parar = threading.Event()

    def servir():
        while not parar.is_set() and not srv.respuesta:  # type: ignore[attr-defined]
            srv.handle_request()

    hilo = threading.Thread(target=servir, daemon=True)
    hilo.start()
    try:
        abierto = abrir_navegador and webbrowser.open(url)
        avisar(i18n.t("nube.lib.gdrive_abre_direccion") + url)
        if abierto:
            fin = time.monotonic() + espera_s
            while time.monotonic() < fin and not srv.respuesta:  # type: ignore[attr-defined]
                time.sleep(0.2)
        texto = srv.respuesta or pedir(  # type: ignore[attr-defined]
            i18n.t("nube.lib.gdrive_pega_direccion"))
    finally:
        parar.set()
        hilo.join(timeout=2)
        srv.server_close()
    code = codigo_de(texto, state)
    return canjear_codigo(code, client_id, client_secret, verifier, redirect_uri, transport=transport)
