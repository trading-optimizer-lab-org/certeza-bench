"""Backends de almacenamiento: GitHub Releases (por defecto), S3/Cloudflare R2, carpeta local sincronizada,
Google Drive (API REST v3), espejo simultaneo de varios destinos y certeza-server propio (`servidor`, solo en modo
equipo: sincroniza el paquete en claro con ETag/If-Match en vez de esta interfaz de paquetes cifrados).

Interfaz comun por proyecto (`rid` = id remoto):
    list_project(rid) -> [RemoteObj]      nombres: r-<rev>[--p-<padres>].mem.enc, latest.mem.enc, snap-<sello>.mem.enc
    get(rid, name) -> bytes
    put_new(rid, name, data)             nunca sobrescribe: si existe, AlreadyExists
    delete(rid, name)
    visibility() -> "privado" | "publico" | "desconocido"
    put_model_file(name, path) / get_model_file(name, dest)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple
from comandos import i18n

MODELS_TAG = "certeza-modelos"


class BackendError(RuntimeError):
    pass


class OfflineError(BackendError):
    pass


class NotFound(BackendError):
    pass


class AlreadyExists(BackendError):
    pass


class RemoteObj(NamedTuple):
    name: str
    size: int


def _httpx():
    import httpx  # type: ignore

    return httpx


def _client(transport=None, timeout: float = 30.0, headers: dict | None = None):
    httpx = _httpx()
    return httpx.Client(transport=transport, timeout=timeout, headers=headers or {}, follow_redirects=False)


def _wrap_network(fn):
    def inner(*a, **kw):
        httpx = _httpx()
        try:
            return fn(*a, **kw)
        except httpx.TransportError as exc:
            raise OfflineError(i18n.t("nube.lib.sin_conexion_nube", exc=exc)) from exc
    inner.__name__ = fn.__name__
    inner.__doc__ = fn.__doc__
    return inner


# =====================================================================
# GITHUB RELEASES
# =====================================================================
class GitHubBackend:
    def __init__(self, repo: str, token: str, api_base: str = "https://api.github.com",
                 upload_base: str = "https://uploads.github.com", transport=None, timeout: float = 30.0):
        self.repo = repo.strip().strip("/")
        self.api = api_base.rstrip("/")
        self.upload_base = upload_base.rstrip("/")
        self._transport = transport
        self._http = _client(transport, timeout, {
            "Authorization": f"Bearer {token.strip()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    def close(self) -> None:
        self._http.close()

    def set_timeout(self, seconds: float) -> None:
        self._http.timeout = _httpx().Timeout(max(1.0, seconds))

    @staticmethod
    def tag_for(rid: str) -> str:
        return f"certeza-proy-{rid}"

    def _repo_url(self, path: str = "") -> str:
        return f"{self.api}/repos/{self.repo}{path}"

    @_wrap_network
    def _release(self, tag: str, create: bool = False) -> dict | None:
        r = self._http.get(self._repo_url(f"/releases/tags/{urllib.parse.quote(tag, safe='')}"))
        if r.status_code == 200:
            return r.json()
        if r.status_code != 404:
            raise BackendError(i18n.t("nube.lib.gh_error_leer_release", status=r.status_code, tag=tag, texto=r.text[:200]))
        if not create:
            return None
        payload = {"tag_name": tag, "name": tag, "draft": False, "prerelease": False,
                   "body": "Almacen cifrado E2EE gestionado por certeza (AES-256-GCM)."}
        r2 = self._http.post(self._repo_url("/releases"), json=payload)
        if r2.status_code == 201:
            return r2.json()
        if r2.status_code == 422:
            again = self._http.get(self._repo_url(f"/releases/tags/{urllib.parse.quote(tag, safe='')}"))
            if again.status_code == 200:
                return again.json()  # otro cliente la creo a la vez
            if self._repo_is_empty():
                self._init_empty_repo()
                r3 = self._http.post(self._repo_url("/releases"), json=payload)
                if r3.status_code == 201:
                    return r3.json()
                raise BackendError(i18n.t("nube.lib.gh_error_crear_release", status=r3.status_code, tag=tag, texto=r3.text[:200]))
        raise BackendError(i18n.t("nube.lib.gh_error_crear_release", status=r2.status_code, tag=tag, texto=r2.text[:200]))

    def _repo_is_empty(self) -> bool:
        r = self._http.get(self._repo_url("/commits"), params={"per_page": 1})
        return r.status_code == 409

    def _init_empty_repo(self) -> None:
        import base64

        content = base64.b64encode(b"# certeza-vault\nAlmacen cifrado E2EE gestionado por certeza.\n").decode("ascii")
        r = self._http.put(self._repo_url("/contents/README.md"), json={"message": "init certeza-vault", "content": content})
        if r.status_code not in (200, 201):
            raise BackendError(i18n.t("nube.lib.gh_error_inicializar", status=r.status_code, texto=r.text[:200]))

    @_wrap_network
    def _assets(self, release: dict) -> list[dict]:
        out = []
        page = 1
        while True:
            r = self._http.get(self._repo_url(f"/releases/{release['id']}/assets"), params={"per_page": 100, "page": page})
            if r.status_code != 200:
                raise BackendError(i18n.t("nube.lib.gh_error_listar_assets", status=r.status_code, texto=r.text[:200]))
            batch = r.json()
            out.extend(batch)
            if len(batch) < 100:
                return out
            page += 1

    @staticmethod
    def _completo(asset: dict) -> bool:
        """Una subida cortada (502 de GitHub) o en curso deja un asset vacio en estado distinto de
        `uploaded`: no es una revision y no se lista ni se descarga."""
        return asset.get("state", "uploaded") == "uploaded"

    def _find(self, tag: str, name: str) -> tuple[dict | None, dict | None]:
        rel = self._release(tag)
        if rel is None:
            return None, None
        return rel, next((a for a in self._assets(rel) if a.get("name") == name and self._completo(a)), None)

    def list_project(self, rid: str) -> list[RemoteObj]:
        rel = self._release(self.tag_for(rid))
        if rel is None:
            return []
        return sorted(RemoteObj(a["name"], int(a.get("size", 0))) for a in self._assets(rel) if self._completo(a))

    @_wrap_network
    def _download(self, asset: dict, dest: Path | None = None) -> bytes:
        url = self._repo_url(f"/releases/assets/{asset['id']}")
        r = self._http.get(url, headers={"Accept": "application/octet-stream"})
        if r.status_code in (301, 302, 303, 307, 308):
            # La descarga real esta en otro dominio: se pide sin la cabecera de autorizacion.
            with _client(self._transport, self._http.timeout.read or 60.0) as plain:
                return self._fetch(plain, r.headers["location"], dest)
        if r.status_code != 200:
            raise BackendError(i18n.t("nube.lib.gh_error_descargar", status=r.status_code, nombre=asset.get('name')))
        if dest is not None:
            dest.write_bytes(r.content)
        return r.content

    @staticmethod
    def _fetch(client, url: str, dest: Path | None) -> bytes:
        if dest is None:
            r = client.get(url)
            if r.status_code != 200:
                raise BackendError(i18n.t("nube.lib.descarga_fallida", status=r.status_code))
            return r.content
        with client.stream("GET", url) as r:
            if r.status_code != 200:
                raise BackendError(i18n.t("nube.lib.descarga_fallida", status=r.status_code))
            with open(dest, "wb") as fh:
                for chunk in r.iter_bytes(chunk_size=1024 * 1024):
                    fh.write(chunk)
        return b""

    def get(self, rid: str, name: str) -> bytes:
        _, asset = self._find(self.tag_for(rid), name)
        if asset is None:
            raise NotFound(i18n.t("nube.lib.no_existe_en", name=name, tag=self.tag_for(rid)))
        return self._download(asset)

    @_wrap_network
    def _upload(self, release: dict, name: str, content, size: int) -> dict:
        raw = release.get("upload_url", "")
        base = raw.split("{", 1)[0] if raw else f"{self.upload_base}/repos/{self.repo}/releases/{release['id']}/assets"
        r = self._http.post(f"{base}?name={urllib.parse.quote(name, safe='')}", content=content,
                            headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)})
        if r.status_code == 422:
            raise AlreadyExists(i18n.t("nube.lib.ya_existe", name=name))
        if r.status_code != 201:
            raise BackendError(i18n.t("nube.lib.gh_error_subir", status=r.status_code, name=name, texto=r.text[:200]))
        data = r.json()
        if int(data.get("size", -1)) != size:
            raise BackendError(i18n.t("nube.lib.gh_tamano", tamano=data.get('size'), name=name, esperados=size))
        return data

    def put_new(self, rid: str, name: str, data: bytes) -> None:
        rel = self._release(self.tag_for(rid), create=True)
        assets = self._assets(rel)
        if any(a.get("name") == name for a in assets):
            raise AlreadyExists(i18n.t("nube.lib.ya_existe", name=name))
        self._limpiar_cortadas(assets)
        self._upload(rel, name, data, len(data))

    def _limpiar_cortadas(self, assets: list[dict], edad_s: float = 3600.0) -> None:
        """Las subidas cortadas no se listan, pero ocupan sitio en el tope de 1000 archivos por release.
        Se borran las de mas de una hora: las recientes pueden ser la subida en curso de otro equipo."""
        ahora = dt.datetime.now(dt.timezone.utc)
        for a in assets:
            if self._completo(a):
                continue
            try:
                creada = dt.datetime.fromisoformat(str(a.get("created_at", "")).replace("Z", "+00:00"))
            except ValueError:
                continue
            if creada.tzinfo is not None and (ahora - creada).total_seconds() > edad_s:
                try:
                    self._delete_asset(int(a["id"]))
                except (BackendError, KeyError, ValueError):
                    pass

    @_wrap_network
    def _delete_asset(self, asset_id: int) -> None:
        r = self._http.delete(self._repo_url(f"/releases/assets/{asset_id}"))
        if r.status_code not in (204, 404):
            raise BackendError(i18n.t("nube.lib.gh_error_borrar_asset", status=r.status_code))

    def delete(self, rid: str, name: str) -> None:
        _, asset = self._find(self.tag_for(rid), name)
        if asset is not None:
            self._delete_asset(int(asset["id"]))

    @_wrap_network
    def visibility(self) -> str:
        r = self._http.get(self._repo_url())
        if r.status_code != 200:
            return "desconocido"
        data = r.json()
        vis = str(data.get("visibility") or "").lower()
        if data.get("private") is True and vis in ("", "private"):
            return "privado"
        if vis == "internal":
            return "interno"
        if data.get("private") is False or vis == "public":
            return "publico"
        return "desconocido"

    # ----------------------------- modelos -----------------------------
    @staticmethod
    def model_name(carpeta: str, rel: str) -> str:
        return f"{carpeta}__{rel.replace('/', '__')}"

    def put_model_file(self, carpeta: str, rel_path: str, path: Path) -> None:
        """Sube con nombre temporal, verifica y solo entonces retira la version anterior."""
        name = self.model_name(carpeta, rel_path)
        rel = self._release(MODELS_TAG, create=True)
        tmp_name = f"{name}.subiendo-{secrets.token_hex(3)}"
        size = path.stat().st_size
        with open(path, "rb") as fh:
            new = self._upload(rel, tmp_name, fh, size)
        old = next((a for a in self._assets(rel) if a.get("name") == name), None)
        if old is not None:
            self._delete_asset(int(old["id"]))
        r = self._http.patch(self._repo_url(f"/releases/assets/{new['id']}"), json={"name": name})
        if r.status_code != 200:
            raise BackendError(i18n.t("nube.lib.gh_error_renombrar", status=r.status_code, nombre=tmp_name))

    def get_model_file(self, carpeta: str, rel_path: str, dest: Path) -> None:
        name = self.model_name(carpeta, rel_path)
        _, asset = self._find(MODELS_TAG, name)
        if asset is None:
            raise NotFound(i18n.t("nube.lib.modelo_no_existe", name=name))
        self._download(asset, dest)


# =====================================================================
# S3 / CLOUDFLARE R2 (AWS SigV4 en Python puro)
# =====================================================================
def _q(s: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(s, safe=safe)


class S3Backend:
    def __init__(self, endpoint: str, bucket: str, access_key: str, secret_key: str, region: str = "auto",
                 session_token: str = "", transport=None, timeout: float = 60.0, now=None):
        parsed = urllib.parse.urlparse(endpoint.rstrip("/"))
        self.origin = f"{parsed.scheme}://{parsed.netloc}"
        self.host = parsed.netloc
        self.base_path = parsed.path.rstrip("/")
        self.bucket = bucket.strip("/")
        self.access_key = access_key.strip()
        self.secret_key = secret_key.strip()
        self.region = (region or "auto").strip() or "auto"
        self.session_token = (session_token or "").strip()
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))
        self._transport = transport
        self._http = _client(transport, timeout)

    def close(self) -> None:
        self._http.close()

    def set_timeout(self, seconds: float) -> None:
        self._http.timeout = _httpx().Timeout(max(1.0, seconds))

    def canonical_path(self, key: str = "") -> str:
        path = f"{self.base_path}/{_q(self.bucket)}"
        if key:
            path += "/" + "/".join(_q(seg) for seg in key.lstrip("/").split("/"))
        return path

    def sign(self, method: str, path: str, query: list[tuple[str, str]], payload_hash: str,
             extra: dict | None = None) -> dict:
        now = self._now()
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        day = now.strftime("%Y%m%d")
        headers = {"host": self.host, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date}
        if self.session_token:
            headers["x-amz-security-token"] = self.session_token
        for k, v in (extra or {}).items():
            headers[k.lower()] = str(v).strip()
        canonical_query = "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(query))
        names = sorted(headers)
        canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in names)
        signed = ";".join(names)
        creq = "\n".join([method, path, canonical_query, canonical_headers, signed, payload_hash])
        scope = f"{day}/{self.region}/s3/aws4_request"
        sts = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(creq.encode("utf-8")).hexdigest()])

        def h(key: bytes, msg: str) -> bytes:
            return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

        k = h(h(h(h(("AWS4" + self.secret_key).encode("utf-8"), day), self.region), "s3"), "aws4_request")
        sig = hmac.new(k, sts.encode("utf-8"), hashlib.sha256).hexdigest()
        headers["authorization"] = (f"AWS4-HMAC-SHA256 Credential={self.access_key}/{scope}, "
                                    f"SignedHeaders={signed}, Signature={sig}")
        return headers

    def _url(self, path: str, query: list[tuple[str, str]]) -> str:
        qs = "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(query))
        return f"{self.origin}{path}" + (f"?{qs}" if qs else "")

    @_wrap_network
    def _request(self, method: str, key: str = "", query: list[tuple[str, str]] | None = None,
                 data: bytes | None = None, extra: dict | None = None):
        query = query or []
        payload_hash = hashlib.sha256(data or b"").hexdigest()
        path = self.canonical_path(key)
        headers = self.sign(method, path, query, payload_hash, extra)
        return self._http.request(method, self._url(path, query), content=data, headers=headers)

    def list_prefix(self, prefix: str) -> list[RemoteObj]:
        out: list[RemoteObj] = []
        token = ""
        while True:
            query = [("list-type", "2"), ("prefix", prefix)]
            if token:
                query.append(("continuation-token", token))
            r = self._request("GET", "", query)
            if r.status_code != 200:
                raise BackendError(i18n.t("nube.lib.s3_error_listar", status=r.status_code, prefix=prefix, texto=r.text[:200]))
            root = ET.fromstring(r.text)
            ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
            for c in root.findall(f"{ns}Contents"):
                key = c.findtext(f"{ns}Key") or ""
                out.append(RemoteObj(key, int(c.findtext(f"{ns}Size") or 0)))
            if (root.findtext(f"{ns}IsTruncated") or "false").lower() != "true":
                return out
            token = root.findtext(f"{ns}NextContinuationToken") or ""
            if not token:
                return out

    @staticmethod
    def key_for(rid: str, name: str) -> str:
        if name == "latest.mem.enc":
            return f"proyectos/{rid}/latest.mem.enc"
        if name.startswith("snap-"):
            return f"proyectos/{rid}/snapshots/{name[5:]}"
        return f"proyectos/{rid}/revs/{name}"

    def list_project(self, rid: str) -> list[RemoteObj]:
        out = []
        for obj in self.list_prefix(f"proyectos/{rid}/"):
            rest = obj.name[len(f"proyectos/{rid}/"):]
            if rest.startswith("revs/"):
                out.append(RemoteObj(rest[5:], obj.size))
            elif rest.startswith("snapshots/"):
                out.append(RemoteObj("snap-" + rest[10:], obj.size))
            elif rest == "latest.mem.enc":
                out.append(RemoteObj(rest, obj.size))
        return sorted(out)

    def get(self, rid: str, name: str) -> bytes:
        r = self._request("GET", self.key_for(rid, name))
        if r.status_code == 404:
            raise NotFound(i18n.t("nube.lib.no_existe", name=name))
        if r.status_code != 200:
            raise BackendError(i18n.t("nube.lib.s3_error_leer", status=r.status_code, name=name))
        return r.content

    def put_new(self, rid: str, name: str, data: bytes) -> None:
        key = self.key_for(rid, name)
        r = self._request("PUT", key, data=data, extra={"if-none-match": "*", "content-type": "application/octet-stream"})
        if r.status_code == 412:
            raise AlreadyExists(i18n.t("nube.lib.ya_existe", name=name))
        if r.status_code in (400, 501) and "NotImplemented" in r.text:
            # Backend S3 sin escritura condicional: se comprueba antes (los nombres llevan sello aleatorio).
            head = self._request("HEAD", key)
            if head.status_code == 200:
                raise AlreadyExists(i18n.t("nube.lib.ya_existe", name=name))
            if head.status_code != 404:
                raise BackendError(i18n.t("nube.lib.s3_error_comprobar", status=head.status_code, name=name))
            r = self._request("PUT", key, data=data, extra={"content-type": "application/octet-stream"})
        if r.status_code not in (200, 201):
            raise BackendError(i18n.t("nube.lib.s3_error_subir", status=r.status_code, name=name, texto=r.text[:200]))

    def delete(self, rid: str, name: str) -> None:
        r = self._request("DELETE", self.key_for(rid, name))
        if r.status_code not in (200, 204, 404):
            raise BackendError(i18n.t("nube.lib.s3_error_borrar", status=r.status_code, name=name))

    @_wrap_network
    def visibility(self) -> str:
        """Un listado anonimo que responde 200 significa bucket publico. En R2 solo cubre la API S3: el
        acceso publico por r2.dev o un dominio propio no se ve desde aqui (ver aviso_r2)."""
        r = self._http.get(self._url(self.canonical_path(), [("list-type", "2"), ("max-keys", "1")]))
        if r.status_code == 200:
            return "publico"
        if r.status_code in (401, 403):
            return "privado"
        return "desconocido"

    @_wrap_network
    def put_model_file(self, carpeta: str, rel_path: str, path: Path) -> None:
        name = f"{carpeta}/{rel_path}"
        key = f"modelos/{name}"
        cpath = self.canonical_path(key)
        headers = self.sign("PUT", cpath, [], "UNSIGNED-PAYLOAD", {"content-type": "application/octet-stream"})
        with open(path, "rb") as fh:
            r = self._http.put(self._url(cpath, []), content=fh, headers=headers)
        if r.status_code not in (200, 201):
            raise BackendError(i18n.t("nube.lib.s3_error_subir_corto", status=r.status_code, name=name))

    @_wrap_network
    def get_model_file(self, carpeta: str, rel_path: str, dest: Path) -> None:
        name = f"{carpeta}/{rel_path}"
        cpath = self.canonical_path(f"modelos/{name}")
        headers = self.sign("GET", cpath, [], hashlib.sha256(b"").hexdigest())
        with self._http.stream("GET", self._url(cpath, []), headers=headers) as r:
            if r.status_code == 404:
                raise NotFound(i18n.t("nube.lib.modelo_no_existe", name=name))
            if r.status_code != 200:
                raise BackendError(i18n.t("nube.lib.s3_error_descargar", status=r.status_code, name=name))
            with open(dest, "wb") as fh:
                for chunk in r.iter_bytes(chunk_size=1024 * 1024):
                    fh.write(chunk)


def aviso_r2(endpoint: str) -> str:
    """Aviso para endpoints de Cloudflare R2: la comprobacion de privacidad no ve r2.dev ni dominios propios."""
    host = (urllib.parse.urlparse(endpoint or "").hostname or "").lower()
    if host.endswith(".r2.cloudflarestorage.com"):
        return (i18n.t("nube.lib.r2_aviso"))
    return ""


# =====================================================================
# CARPETA LOCAL SINCRONIZADA (Google Drive para escritorio, OneDrive, Dropbox, NAS, USB...)
# =====================================================================
_SEGURO = re.compile(r"[A-Za-z0-9_+=-][A-Za-z0-9._+=-]{0,199}")
_RESERVADOS_WIN = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


def _componente(s: str, que: str) -> str:
    """Un solo nombre de archivo o carpeta, sin rutas, `..`, `:` ni nombres reservados de Windows."""
    s = str(s)
    if (not _SEGURO.fullmatch(s) or s.endswith(".") or ".." in s
            or s.split(".", 1)[0].lower() in _RESERVADOS_WIN):
        raise BackendError(i18n.t("nube.lib.nombre_no_valido", que=que, s=s))
    return s


class FolderBackend:
    """Blobs cifrados en `<raiz>/proyectos/<rid>/<name>` y modelos en `<raiz>/modelos/<carpeta>/<rel>`.

    La escritura es atomica y nunca sobrescribe: se escribe un temporal y se enlaza con su nombre final
    (`os.link` falla si ya existe). Si el sistema de archivos no admite enlaces (exFAT, unidades virtuales),
    en Windows se usa `os.rename` (tampoco sobrescribe) y en el resto una creacion exclusiva."""

    def __init__(self, ruta: str | Path):
        raiz = Path(os.path.expandvars(os.path.expanduser(str(ruta))))
        if not str(ruta).strip() or not raiz.is_absolute():
            raise BackendError(i18n.t("nube.lib.boveda_ruta_absoluta"))
        self.raiz = Path(os.path.realpath(raiz))

    def close(self) -> None:
        pass

    def set_timeout(self, seconds: float) -> None:
        pass

    def _vivo(self) -> None:
        # Unidad de red o USB desconectada: es como no tener red, no un error de datos.
        if not self.raiz.is_dir():
            raise OfflineError(i18n.t("nube.lib.boveda_no_disponible", ruta=self.raiz))

    @staticmethod
    def _es_enlace(p: Path) -> bool:
        """Enlace simbolico o junction. Los marcadores de archivos en la nube de OneDrive o Drive tambien son
        puntos de reanalisis, pero con otra etiqueta, y se aceptan."""
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(st.st_mode):
            return True
        # Las constantes IO_REPARSE_TAG_* solo existen en el modulo stat de Windows (fuera, st_reparse_tag no existe).
        return getattr(st, "st_reparse_tag", 0) in (getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
                                                     getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C))

    def _dentro(self, p: Path) -> Path:
        """Ningun tramo bajo la raiz puede ser un enlace o junction (podria llevar fuera de la boveda). Se mira
        tramo a tramo con lstat: resolver la ruta real falla a ratos en Windows mientras otro proceso la crea."""
        actual = self.raiz
        for parte in p.relative_to(self.raiz).parts:
            actual = actual / parte
            if self._es_enlace(actual):
                raise BackendError(i18n.t("nube.lib.ruta_fuera_boveda", nombre=p.name))
        return p

    def _dir_proyecto(self, rid: str) -> Path:
        return self._dentro(self.raiz / "proyectos" / _componente(rid, i18n.t("nube.lib.que_id_proyecto")))

    def _ruta(self, rid: str, name: str) -> Path:
        return self._dentro(self._dir_proyecto(rid) / _componente(name, i18n.t("nube.lib.que_nombre")))

    def _ruta_modelo(self, carpeta: str, rel_path: str) -> Path:
        partes = [_componente(carpeta, i18n.t("nube.lib.que_carpeta_modelo"))]
        partes += [_componente(seg, i18n.t("nube.lib.que_ruta_modelo")) for seg in str(rel_path).replace("\\", "/").split("/")]
        return self._dentro(self.raiz.joinpath("modelos", *partes))

    def list_project(self, rid: str) -> list[RemoteObj]:
        self._vivo()
        d = self._dir_proyecto(rid)
        if not d.is_dir():
            return []
        out = []
        for p in d.iterdir():
            # Temporales propios y copias de conflicto del cliente de sincronizacion ("x (1).mem.enc") fuera.
            if p.name.startswith(".") or not _SEGURO.fullmatch(p.name) or not p.is_file():
                continue
            try:
                self._dentro(p)
            except BackendError:
                continue
            out.append(RemoteObj(p.name, p.stat().st_size))
        return sorted(out)

    def get(self, rid: str, name: str) -> bytes:
        self._vivo()
        p = self._ruta(rid, name)
        try:
            return p.read_bytes()
        except FileNotFoundError:
            raise NotFound(i18n.t("nube.lib.no_existe_boveda", name=name)) from None
        except OSError as exc:
            raise BackendError(i18n.t("nube.lib.boveda_no_leer", name=name, exc=exc)) from exc

    @staticmethod
    def _escribir_temporal(d: Path, data: bytes) -> Path:
        tmp = d / f".{secrets.token_hex(8)}.part"
        with open(tmp, "xb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        return tmp

    def put_new(self, rid: str, name: str, data: bytes) -> None:
        self._vivo()
        final = self._ruta(rid, name)
        try:
            final.parent.mkdir(parents=True, exist_ok=True)
            self._dentro(final.parent / "x")
            if final.exists():
                raise AlreadyExists(i18n.t("nube.lib.ya_existe", name=name))
            tmp = self._escribir_temporal(final.parent, data)
            try:
                try:
                    os.link(tmp, final)
                except FileExistsError:
                    raise AlreadyExists(i18n.t("nube.lib.ya_existe", name=name)) from None
                except OSError:
                    if os.name == "nt":
                        try:
                            os.rename(tmp, final)  # en Windows no sobrescribe
                        except FileExistsError:
                            raise AlreadyExists(i18n.t("nube.lib.ya_existe", name=name)) from None
                    else:
                        self._crear_exclusivo(final, data)
            finally:
                tmp.unlink(missing_ok=True)
        except (AlreadyExists, BackendError):
            raise
        except OSError as exc:
            raise BackendError(i18n.t("nube.lib.boveda_no_escribir", name=name, exc=exc)) from exc

    @staticmethod
    def _crear_exclusivo(final: Path, data: bytes) -> None:
        try:
            fh = open(final, "xb")
        except FileExistsError:
            raise AlreadyExists(i18n.t("nube.lib.ya_existe", name=final.name)) from None
        try:
            with fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        except BaseException:
            final.unlink(missing_ok=True)
            raise

    def delete(self, rid: str, name: str) -> None:
        self._vivo()
        try:
            self._ruta(rid, name).unlink(missing_ok=True)
        except OSError as exc:
            raise BackendError(i18n.t("nube.lib.boveda_no_borrar", name=name, exc=exc)) from exc

    def visibility(self) -> str:
        self._vivo()
        return "privado"

    def put_model_file(self, carpeta: str, rel_path: str, path: Path) -> None:
        self._vivo()
        dest = self._ruta_modelo(carpeta, rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        self._dentro(dest.parent / "x")
        tmp = dest.parent / f".{secrets.token_hex(8)}.part"
        try:
            shutil.copyfile(path, tmp)
            os.replace(tmp, dest)
        except OSError as exc:
            raise BackendError(i18n.t("nube.lib.boveda_no_copiar", nombre=dest.name, exc=exc)) from exc
        finally:
            tmp.unlink(missing_ok=True)

    def get_model_file(self, carpeta: str, rel_path: str, dest: Path) -> None:
        self._vivo()
        src = self._ruta_modelo(carpeta, rel_path)
        if not src.is_file():
            raise NotFound(i18n.t("nube.lib.modelo_no_existe_ruta", carpeta=carpeta, rel_path=rel_path))
        shutil.copyfile(src, dest)


# =====================================================================
# GOOGLE DRIVE (API REST v3 con httpx; OAuth2 de escritorio con refresh_token)
# =====================================================================
GDRIVE_API = "https://www.googleapis.com/drive/v3"
GDRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
_CARPETA_MIME = "application/vnd.google-apps.folder"
_TROZO = 8 * 1024 * 1024  # multiplo de 256 KiB, como pide la subida reanudable


def _q_drive(s: str) -> str:
    return str(s).replace("\\", "\\\\").replace("'", "\\'")


class GoogleDriveBackend:
    def __init__(self, client_id: str, refresh_token: str, client_secret: str = "", access_token: str = "",
                 expires_at: float = 0.0, root_mode: str = "appDataFolder", folder_id: str = "",
                 folder_name: str = "certeza-vault", on_refresh=None, transport=None, timeout: float = 60.0,
                 now=None, api_base: str = GDRIVE_API, upload_base: str = GDRIVE_UPLOAD,
                 token_url: str = GOOGLE_TOKEN_URL):
        self.client_id = client_id.strip()
        self.client_secret = (client_secret or "").strip()
        self._refresh = refresh_token.strip()
        self._access = (access_token or "").strip()
        self._expira = float(expires_at or 0.0)
        self.root_mode = "folder" if root_mode == "folder" else "appDataFolder"
        self.folder_id = (folder_id or "").strip()
        self.folder_name = (folder_name or "certeza-vault").strip()
        self.on_refresh = on_refresh
        self.api, self.upload_base, self.token_url = api_base.rstrip("/"), upload_base.rstrip("/"), token_url
        self._now = now or time.time
        self._http = _client(transport, timeout)
        self._ids: dict[str, str] = {}

    def close(self) -> None:
        self._http.close()

    def set_timeout(self, seconds: float) -> None:
        self._http.timeout = _httpx().Timeout(max(1.0, seconds))

    @property
    def _space(self) -> str:
        return "appDataFolder" if self.root_mode == "appDataFolder" else "drive"

    # ----------------------------- OAuth -----------------------------
    @staticmethod
    def _motivo(r) -> str:
        """Solo el codigo de error de Google: nunca el cuerpo entero (podria reflejar la peticion)."""
        try:
            err = r.json().get("error")
        except ValueError:
            return ""
        if isinstance(err, dict):
            errs = err.get("errors") or [{}]
            return str(errs[0].get("reason") or err.get("status") or "")[:60]
        return str(err or "")[:60]

    def _renovar(self) -> None:
        data = {"grant_type": "refresh_token", "client_id": self.client_id, "refresh_token": self._refresh}
        if self.client_secret:
            data["client_secret"] = self.client_secret
        try:
            r = self._http.post(self.token_url, data=data)
        except _httpx().TransportError as exc:
            raise OfflineError(i18n.t("nube.lib.google_sin_conexion", tipo=type(exc).__name__)) from None
        if r.status_code != 200:
            raise BackendError(i18n.t("nube.lib.google_rechazo_renovar", status=r.status_code, motivo=self._motivo(r)))
        body = r.json()
        self._access = str(body.get("access_token") or "")
        self._expira = self._now() + float(body.get("expires_in") or 3600)
        nuevo = str(body.get("refresh_token") or "")
        if nuevo and nuevo != self._refresh:
            viejo, self._refresh = self._refresh, nuevo
            if self.on_refresh:
                self.on_refresh(viejo, nuevo)

    def _token(self) -> str:
        if not self._access or self._expira - self._now() < 60:
            self._renovar()
        return self._access

    def _req(self, method: str, url: str, **kw):
        """Peticion autenticada; ante un 401 renueva el acceso y reintenta una vez."""
        for intento in (0, 1):
            headers = dict(kw.pop("headers", None) or {})
            headers["Authorization"] = f"Bearer {self._token()}"
            try:
                r = self._http.request(method, url, headers=headers, **kw)
            except _httpx().TransportError as exc:
                raise OfflineError(i18n.t("nube.lib.gdrive_sin_conexion", tipo=type(exc).__name__)) from None
            if r.status_code != 401 or intento:
                return r
            self._access = ""
            kw["headers"] = {k: v for k, v in headers.items() if k != "Authorization"}
        return r

    def _error(self, r, accion: str) -> BackendError:
        if r.status_code == 404:
            return NotFound(i18n.t("nube.lib.gdrive_no_encuentra", accion=accion))
        return BackendError(i18n.t("nube.lib.gdrive_error", status=r.status_code, accion=accion, motivo=self._motivo(r)).rstrip())

    # ----------------------------- carpetas -----------------------------
    def _listar(self, q: str, fields: str = "id,name,size,createdTime") -> list[dict]:
        out: list[dict] = []
        token = ""
        while True:
            params = {"q": q, "spaces": self._space, "fields": f"nextPageToken,files({fields})",
                      "pageSize": "1000", "orderBy": "createdTime"}
            if token:
                params["pageToken"] = token
            r = self._req("GET", f"{self.api}/files", params=params)
            if r.status_code != 200:
                raise self._error(r, i18n.t("nube.lib.acc_listar"))
            body = r.json()
            out.extend(body.get("files") or [])
            token = body.get("nextPageToken") or ""
            if not token:
                # Orden determinista para elegir siempre el mismo ganador entre nombres repetidos.
                return sorted(out, key=lambda f: (str(f.get("createdTime", "")), str(f.get("id", ""))))

    def _crear_carpeta(self, nombre: str, padre: str) -> str:
        r = self._req("POST", f"{self.api}/files", params={"fields": "id"},
                      json={"name": nombre, "mimeType": _CARPETA_MIME, "parents": [padre]})
        if r.status_code != 200:
            raise self._error(r, i18n.t("nube.lib.acc_crear_carpeta", nombre=nombre))
        mio = str(r.json()["id"])
        # Dos equipos pueden crearla a la vez: gana la mas antigua y la otra se retira.
        todas = self._listar(f"name = '{_q_drive(nombre)}' and '{_q_drive(padre)}' in parents and "
                             f"mimeType = '{_CARPETA_MIME}' and trashed = false", "id,createdTime")
        ganadora = str(todas[0]["id"]) if todas else mio
        if ganadora != mio:
            self._borrar_id(mio)
        return ganadora

    def _carpeta(self, nombre: str, padre: str, crear: bool) -> str | None:
        clave = f"{padre}/{nombre}"
        if clave in self._ids:
            return self._ids[clave]
        hay = self._listar(f"name = '{_q_drive(nombre)}' and '{_q_drive(padre)}' in parents and "
                           f"mimeType = '{_CARPETA_MIME}' and trashed = false", "id,createdTime")
        if hay:
            self._ids[clave] = str(hay[0]["id"])
        elif crear:
            self._ids[clave] = self._crear_carpeta(nombre, padre)
        else:
            return None
        return self._ids[clave]

    def _raiz(self, crear: bool) -> str | None:
        if self.root_mode == "appDataFolder":
            return "appDataFolder"
        if self.folder_id:
            return self.folder_id
        return self._carpeta(self.folder_name, "root", crear)

    def _dir(self, nombre: str, crear: bool) -> str | None:
        raiz = self._raiz(crear)
        return None if raiz is None else self._carpeta(nombre, raiz, crear)

    @staticmethod
    def tag_for(rid: str) -> str:
        return f"certeza-proy-{rid}"

    def _archivos(self, carpeta_id: str, name: str) -> list[dict]:
        return self._listar(f"name = '{_q_drive(name)}' and '{_q_drive(carpeta_id)}' in parents and trashed = false")

    def _borrar_id(self, file_id: str) -> None:
        r = self._req("DELETE", f"{self.api}/files/{urllib.parse.quote(file_id, safe='')}")
        if r.status_code not in (200, 204, 404):
            raise self._error(r, i18n.t("nube.lib.acc_borrar"))

    def _bajar(self, file_id: str, dest: Path | None = None) -> bytes:
        url = f"{self.api}/files/{urllib.parse.quote(file_id, safe='')}"
        if dest is None:
            r = self._req("GET", url, params={"alt": "media"})
            if r.status_code != 200:
                raise self._error(r, i18n.t("nube.lib.acc_descargar"))
            return r.content
        for intento in (0, 1):
            try:
                with self._http.stream("GET", url, params={"alt": "media"},
                                       headers={"Authorization": f"Bearer {self._token()}"}) as r:
                    if r.status_code == 401 and not intento:
                        self._access = ""
                        continue
                    if r.status_code != 200:
                        r.read()
                        raise self._error(r, i18n.t("nube.lib.acc_descargar"))
                    with open(dest, "wb") as fh:
                        for chunk in r.iter_bytes(chunk_size=1024 * 1024):
                            fh.write(chunk)
                    return b""
            except _httpx().TransportError as exc:
                raise OfflineError(i18n.t("nube.lib.gdrive_sin_conexion", tipo=type(exc).__name__)) from None
        raise BackendError(i18n.t("nube.lib.gdrive_no_acepto_descargar"))

    # ----------------------------- interfaz -----------------------------
    def list_project(self, rid: str) -> list[RemoteObj]:
        d = self._dir(self.tag_for(rid), crear=False)
        if d is None:
            return []
        vistos: dict[str, int] = {}
        for f in self._listar(f"'{_q_drive(d)}' in parents and trashed = false and mimeType != '{_CARPETA_MIME}'"):
            vistos.setdefault(str(f.get("name")), int(f.get("size") or 0))  # el mas antiguo gana
        return sorted(RemoteObj(n, s) for n, s in vistos.items())

    def get(self, rid: str, name: str) -> bytes:
        d = self._dir(self.tag_for(rid), crear=False)
        hay = self._archivos(d, name) if d else []
        if not hay:
            raise NotFound(i18n.t("nube.lib.no_existe_en", name=name, tag=self.tag_for(rid)))
        return self._bajar(str(hay[0]["id"]))

    def _subir_multipart(self, carpeta_id: str, name: str, data: bytes) -> dict:
        frontera = f"certeza-{secrets.token_hex(12)}"
        meta = json.dumps({"name": name, "parents": [carpeta_id]}).encode("utf-8")
        cuerpo = (f"--{frontera}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("ascii") + meta
                  + f"\r\n--{frontera}\r\nContent-Type: application/octet-stream\r\n\r\n".encode("ascii") + data
                  + f"\r\n--{frontera}--\r\n".encode("ascii"))
        r = self._req("POST", f"{self.upload_base}/files",
                      params={"uploadType": "multipart", "fields": "id,name,size,createdTime"}, content=cuerpo,
                      headers={"Content-Type": f"multipart/related; boundary={frontera}"})
        if r.status_code not in (200, 201):
            raise self._error(r, i18n.t("nube.lib.acc_subir", name=name))
        return r.json()

    def put_new(self, rid: str, name: str, data: bytes) -> None:
        d = self._dir(self.tag_for(rid), crear=True)
        if self._archivos(d, name):
            raise AlreadyExists(i18n.t("nube.lib.ya_existe", name=name))
        nuevo = self._subir_multipart(d, name, data)
        mio = str(nuevo["id"])
        # Drive admite nombres repetidos: si otro equipo subio el mismo nombre a la vez, gana el mas antiguo
        # (createdTime, id) y el perdedor retira el suyo.
        hay = self._archivos(d, name)
        if hay and str(hay[0]["id"]) != mio:
            self._borrar_id(mio)
            raise AlreadyExists(i18n.t("nube.lib.ya_existe_simultanea", name=name))
        if int(nuevo.get("size", len(data))) != len(data):
            self._borrar_id(mio)
            raise BackendError(i18n.t("nube.lib.gdrive_tamano", tamano=nuevo.get('size'), name=name, esperados=len(data)))

    def delete(self, rid: str, name: str) -> None:
        d = self._dir(self.tag_for(rid), crear=False)
        for f in (self._archivos(d, name) if d else []):
            self._borrar_id(str(f["id"]))

    def visibility(self) -> str:
        if self.root_mode == "appDataFolder":
            return "privado"  # carpeta oculta de la aplicacion: no se puede compartir
        raiz = self._raiz(crear=False)
        if raiz is None:
            return "privado"  # aun no existe: se creara privada
        # La raiz y cada subcarpeta (proyectos y modelos) se pueden compartir por separado: se miran todas las
        # que Drive marca como compartidas. Un archivo compartido de uno en uno no se ve desde aqui.
        carpetas = [raiz] + [str(f["id"]) for f in self._listar(
            f"'{_q_drive(raiz)}' in parents and mimeType = '{_CARPETA_MIME}' and trashed = false", "id,shared")
            if f.get("shared")]
        peor = "privado"
        for fid in carpetas:
            r = self._req("GET", f"{self.api}/files/{urllib.parse.quote(fid, safe='')}/permissions",
                          params={"fields": "permissions(type,role)"})
            if r.status_code != 200:
                return "desconocido"
            tipos = {str(p.get("type")) for p in r.json().get("permissions") or []}
            if "anyone" in tipos:
                return "publico"
            if "domain" in tipos:
                peor = "interno"
        return peor

    # ----------------------------- modelos -----------------------------
    model_name = staticmethod(GitHubBackend.model_name)

    def _subir_reanudable(self, carpeta_id: str, name: str, path: Path) -> str:
        total = path.stat().st_size
        r = self._req("POST", f"{self.upload_base}/files", params={"uploadType": "resumable", "fields": "id,size"},
                      json={"name": name, "parents": [carpeta_id]},
                      headers={"X-Upload-Content-Type": "application/octet-stream",
                               "X-Upload-Content-Length": str(total)})
        sesion = r.headers.get("location", "")
        if r.status_code != 200 or not sesion:
            raise self._error(r, i18n.t("nube.lib.acc_iniciar_subida", name=name))
        destino, base = urllib.parse.urlparse(sesion), urllib.parse.urlparse(self.upload_base)
        if (destino.scheme, destino.hostname) != (base.scheme, base.hostname):
            raise BackendError(i18n.t("nube.lib.gdrive_sesion_otro_dominio"))
        inicio = 0
        with open(path, "rb") as fh:
            while True:
                fh.seek(inicio)
                trozo = fh.read(_TROZO)
                fin = inicio + len(trozo) - 1
                rango = f"bytes {inicio}-{fin}/{total}" if trozo else f"bytes */{total}"
                r = self._req("PUT", sesion, content=trozo, headers={"Content-Range": rango})
                if r.status_code in (200, 201):
                    if int(r.json().get("size", total)) != total:
                        raise BackendError(i18n.t("nube.lib.gdrive_tamano_distinto", name=name))
                    return str(r.json()["id"])
                if r.status_code != 308:
                    raise self._error(r, i18n.t("nube.lib.acc_subir", name=name))
                rec = r.headers.get("range", "")
                inicio = int(rec.rsplit("-", 1)[1]) + 1 if rec else 0

    def put_model_file(self, carpeta: str, rel_path: str, path: Path) -> None:
        """Sube con nombre temporal y solo al terminar retira la version anterior y renombra."""
        name = self.model_name(carpeta, rel_path)
        d = self._dir(MODELS_TAG, crear=True)
        nuevo = self._subir_reanudable(d, f"{name}.subiendo-{secrets.token_hex(3)}", path)
        for f in self._archivos(d, name):
            self._borrar_id(str(f["id"]))
        r = self._req("PATCH", f"{self.api}/files/{urllib.parse.quote(nuevo, safe='')}", json={"name": name})
        if r.status_code != 200:
            raise self._error(r, i18n.t("nube.lib.acc_renombrar", name=name))

    def get_model_file(self, carpeta: str, rel_path: str, dest: Path) -> None:
        name = self.model_name(carpeta, rel_path)
        d = self._dir(MODELS_TAG, crear=False)
        hay = self._archivos(d, name) if d else []
        if not hay:
            raise NotFound(i18n.t("nube.lib.modelo_no_existe", name=name))
        self._bajar(str(hay[0]["id"]), dest)


# =====================================================================
# ESPEJO SIMULTANEO: un destino principal y 1+ espejos con los mismos blobs cifrados
# =====================================================================
# =====================================================================
# CERTEZA-SERVER PROPIO (solo modo equipo)
# =====================================================================
class ConflictoRevision(BackendError):
    """El espacio cambio en el servidor desde que se leyo (412): hay que volver a exportar y mezclar."""


class ServidorBackend:
    """certeza-server alojado por uno mismo (`docs/certeza-server.md`). No cifra de extremo a extremo: el servidor
    necesita el texto para buscar, asi que la politica solo lo deja crear en modo `equipo` (ver `_uno`).

    No guarda los paquetes cifrados por revision de los demas backends: sincroniza el paquete en claro del espacio
    con `GET /v1/exportar` (devuelve el ETag) y `POST /v1/importar` con `If-Match` (412 -> ConflictoRevision).
    La credencial viaja como `Authorization: Bearer`; por eso exige https salvo en el propio equipo."""

    def __init__(self, url: str, clave: str, transport=None, timeout: float = 60.0):
        partes = urllib.parse.urlsplit(str(url or "").strip())
        if partes.scheme not in ("https", "http") or not partes.hostname or partes.query or partes.fragment:
            raise BackendError(i18n.t("nube.lib.servidor_url_no_valida"))
        if partes.scheme == "http" and not _politica().politica_direccion_local(partes.hostname):
            raise BackendError(i18n.t("nube.lib.servidor_sin_tls"))
        if not clave:
            raise BackendError(i18n.t("nube.lib.servidor_falta_clave"))
        self.url = urllib.parse.urlunsplit((partes.scheme, partes.netloc, partes.path.rstrip("/"), "", ""))
        self.client = _client(transport, timeout, {"Authorization": f"Bearer {clave}", "Accept": "application/json"})

    def close(self) -> None:
        self.client.close()

    def set_timeout(self, seconds: float) -> None:
        self.client.timeout = _httpx().Timeout(seconds)

    @staticmethod
    def _error(r, accion: str) -> BackendError:
        """Solo el codigo de error del servidor: nunca el cuerpo entero."""
        try:
            code = str(r.json().get("error") or "")[:40]
        except (ValueError, AttributeError):
            code = ""
        if r.status_code == 412:
            return ConflictoRevision(i18n.t("nube.lib.servidor_cambio", accion=accion))
        if r.status_code in (401, 403):
            return BackendError(i18n.t("nube.lib.servidor_credencial", accion=accion, status=r.status_code, codigo=code).rstrip())
        if r.status_code in (502, 503, 504):
            return OfflineError(i18n.t("nube.lib.servidor_no_disponible", accion=accion, status=r.status_code))
        return BackendError(i18n.t("nube.lib.servidor_error", status=r.status_code, accion=accion, codigo=code).rstrip())

    @_wrap_network
    def exportar(self) -> tuple[bytes, str]:
        """(paquete tar.gz del espacio, ETag de su revision)."""
        r = self.client.get(self.url + "/v1/exportar")
        if r.status_code != 200 or not r.headers.get("etag"):
            raise self._error(r, i18n.t("nube.lib.acc_exportar"))
        return r.content, r.headers["etag"]

    @_wrap_network
    def importar(self, datos: bytes, etag: str) -> str:
        """Sustituye el espacio si sigue en la revision `etag` (la de `exportar`). Devuelve el ETag nuevo."""
        if not etag:
            raise BackendError(i18n.t("nube.lib.servidor_falta_etag"))
        r = self.client.post(self.url + "/v1/importar", content=datos,
                             headers={"If-Match": etag, "Content-Type": "application/gzip"})
        if r.status_code != 200:
            raise self._error(r, i18n.t("nube.lib.acc_importar"))
        return r.headers.get("etag", "")

    def visibility(self) -> str:
        return "privado"  # toda peticion exige credencial; lo que no hay es cifrado de extremo a extremo

    def _sin_paquetes_cifrados(self, *_a, **_kw):
        raise BackendError(i18n.t("nube.lib.servidor_sin_revision"))

    list_project = get = put_new = delete = put_model_file = get_model_file = _sin_paquetes_cifrados


_GRAVEDAD = {"privado": 0, "desconocido": 1, "interno": 2, "publico": 3}


class MirrorBackend:
    """Escribe en el principal (sus errores se propagan) y despues en cada espejo (sus errores son avisos).
    Lee del principal y, si falla, del primer espejo que responda. El cifrado se hace una sola vez fuera:
    todos los destinos guardan exactamente los mismos bytes."""

    MAX_CURA = 50  # objetos que se copian como mucho a un espejo rezagado al subir

    def __init__(self, primario, espejos: list, nombres: list[str] | None = None, avisos: list[str] | None = None):
        self.primario = primario
        self.espejos = list(espejos)
        self.nombres = list(nombres or [i18n.t("nube.lib.espejo_nombre", n=i + 1) for i in range(len(self.espejos))])
        self.avisos: list[str] = list(avisos or [])
        self._apartados: set[int] = set()  # espejos sin verificar o caidos: no reciben escrituras en este proceso
        self._curados: set[str] = set()

    def _avisar(self, i: int, accion: str, exc: Exception) -> None:
        msg = (i18n.t("nube.lib.espejo_fallo", nombre=self.nombres[i], accion=accion, tipo=type(exc).__name__, texto=str(exc)[:160]))
        if msg not in self.avisos:
            self.avisos.append(msg)

    @property
    def sin_verificar(self) -> bool:
        return bool(self._apartados)

    def _destinos_escritura(self):
        return [(i, e) for i, e in enumerate(self.espejos) if i not in self._apartados]

    def close(self) -> None:
        for b in (self.primario, *self.espejos):
            if hasattr(b, "close"):
                b.close()

    def set_timeout(self, seconds: float) -> None:
        for b in (self.primario, *self.espejos):
            if hasattr(b, "set_timeout"):
                b.set_timeout(seconds)

    # ----------------------------- escritura -----------------------------
    def put_new(self, rid: str, name: str, data: bytes) -> None:
        self.primario.put_new(rid, name, data)
        for i, e in self._destinos_escritura():
            try:
                e.put_new(rid, name, data)
            except AlreadyExists:
                pass
            except (BackendError, OSError) as exc:
                self._apartados.add(i)
                self._avisar(i, i18n.t("nube.lib.espejo_acc_subir", name=name), exc)
                continue
            if rid not in self._curados:
                self._curados.add(rid)
                self._curar(i, e, rid)

    def _curar(self, i: int, espejo, rid: str) -> None:
        """Auto-curacion ligera: lo que el espejo no tiene del principal se copia sin re-cifrar."""
        try:
            tiene = {o.name for o in espejo.list_project(rid)}
            faltan = [o.name for o in self.primario.list_project(rid) if o.name not in tiene][:self.MAX_CURA]
            for n in faltan:
                try:
                    espejo.put_new(rid, n, self.primario.get(rid, n))
                except (AlreadyExists, NotFound):
                    pass
        except (BackendError, OSError) as exc:
            self._avisar(i, i18n.t("nube.lib.espejo_acc_ponerse"), exc)

    def delete(self, rid: str, name: str) -> None:
        self.primario.delete(rid, name)
        for i, e in self._destinos_escritura():
            try:
                e.delete(rid, name)
            except NotFound:
                pass
            except (BackendError, OSError) as exc:
                self._apartados.add(i)
                self._avisar(i, i18n.t("nube.lib.espejo_acc_borrar", name=name), exc)

    def put_model_file(self, carpeta: str, rel_path: str, path: Path) -> None:
        self.primario.put_model_file(carpeta, rel_path, path)
        for i, e in self._destinos_escritura():
            try:
                e.put_model_file(carpeta, rel_path, path)
            except (BackendError, OSError) as exc:
                self._apartados.add(i)
                self._avisar(i, i18n.t("nube.lib.espejo_acc_subir_modelo", carpeta=carpeta, rel_path=rel_path), exc)

    # ----------------------------- lectura -----------------------------
    def _leer(self, metodo: str, *args):
        try:
            return getattr(self.primario, metodo)(*args)
        except (BackendError, OSError) as exc_primario:
            for i, e in enumerate(self.espejos):
                try:
                    out = getattr(e, metodo)(*args)
                except (BackendError, OSError):
                    continue
                aviso = i18n.t("nube.lib.espejo_principal_caido", tipo=type(exc_primario).__name__, nombre=self.nombres[i])
                if aviso not in self.avisos:
                    self.avisos.append(aviso)
                return out
            raise

    def list_project(self, rid: str) -> list[RemoteObj]:
        return self._leer("list_project", rid)

    def get(self, rid: str, name: str) -> bytes:
        return self._leer("get", rid, name)

    def get_model_file(self, carpeta: str, rel_path: str, dest: Path) -> None:
        return self._leer("get_model_file", carpeta, rel_path, dest)

    # ----------------------------- privacidad -----------------------------
    def visibility(self) -> str:
        peor = self.primario.visibility()
        for i, e in enumerate(self.espejos):
            try:
                v = e.visibility()
            except (BackendError, OSError) as exc:
                self._apartados.add(i)
                self._avisar(i, i18n.t("nube.lib.espejo_acc_privado"), exc)
                continue
            if v in ("publico", "interno"):
                # Un espejo abierto frena la subida entera y ademas no recibe nada en este proceso (tampoco modelos).
                self._apartados.add(i)
                self.avisos.append(i18n.t("nube.lib.espejo_no_privado", nombre=self.nombres[i], valor=v))
                if _GRAVEDAD[v] > _GRAVEDAD.get(peor, 1):
                    peor = v
            elif v != "privado":
                self._apartados.add(i)
                self._avisar(i, i18n.t("nube.lib.espejo_acc_privado"), BackendError(i18n.t("nube.lib.visibilidad_valor", valor=v)))
        return peor

    # ----------------------------- reconciliacion -----------------------------
    def reconciliar(self, rid: str, permitir_desconocida: bool = False) -> dict:
        """Union de los blobs de todos los destinos: a cada uno se le copia lo que le falta, sin re-cifrar ni
        sobrescribir. Solo se escribe en destinos privados. Una revision antigua resucitada en el principal la
        vuelve a retirar la rotacion en la siguiente subida."""
        destinos = [("principal", self.primario), *zip(self.nombres, self.espejos)]
        listas: dict[int, set[str]] = {}
        errores: dict[str, str] = {}
        for k, (nombre, b) in enumerate(destinos):
            try:
                listas[k] = {o.name for o in b.list_project(rid)}
            except (BackendError, OSError) as exc:
                errores[nombre] = i18n.t("nube.lib.no_se_pudo_listar", tipo=type(exc).__name__, texto=str(exc)[:120])
        union = set().union(*listas.values()) if listas else set()
        copiados: dict[str, int] = {}
        for k, nombres in listas.items():
            nombre, b = destinos[k]
            faltan = sorted(union - nombres)
            if not faltan:
                copiados[nombre] = 0
                continue
            try:
                v = b.visibility()
            except (BackendError, OSError) as exc:
                errores[nombre] = i18n.t("nube.lib.no_comprobar_privado", tipo=type(exc).__name__)
                continue
            if not (v == "privado" or (v == "desconocido" and permitir_desconocida)):
                errores[nombre] = i18n.t("nube.lib.no_privado_no_copia", valor=v)
                continue
            n = 0
            for name in faltan:
                fuente = next(j for j in sorted(listas) if name in listas[j])
                try:
                    b.put_new(rid, name, destinos[fuente][1].get(rid, name))
                    n += 1
                except AlreadyExists:
                    pass
                except (BackendError, OSError) as exc:
                    errores[nombre] = i18n.t("nube.lib.copia_cortada", name=name, tipo=type(exc).__name__, texto=str(exc)[:120])
                    break
            copiados[nombre] = n
        return {"copiados": copiados, "errores": errores, "total": len(union)}


def _politica():
    """Politica de privacidad del proceso (motor/politica.py): la activa certeza.py, mcp_server.py o el entorno."""
    from registro import cargar_motor  # perezoso: el motor solo se carga al crear un backend

    return cargar_motor()


def _uno(cfg: dict, transport=None, on_refresh=None):
    tipo = cfg.get("backend", "github")
    _politica().politica_comprobar_backend(tipo)  # air-gapped: ninguno; privado: todos menos 'servidor'
    if tipo == "github":
        return GitHubBackend(cfg["repo"], cfg["token"], cfg.get("api_base", "https://api.github.com"),
                             cfg.get("upload_base", "https://uploads.github.com"), transport=transport)
    if tipo == "s3":
        return S3Backend(cfg["endpoint"], cfg["bucket"], cfg["access_key"], cfg["secret_key"],
                         cfg.get("region", "auto"), cfg.get("session_token", ""), transport=transport)
    if tipo == "carpeta":
        return FolderBackend(cfg["ruta"])
    if tipo == "gdrive":
        return GoogleDriveBackend(cfg["client_id"], cfg["refresh_token"], cfg.get("client_secret", ""),
                                  cfg.get("access_token", ""), float(cfg.get("expires_at") or 0),
                                  cfg.get("root_mode", "appDataFolder"), cfg.get("folder_id", ""),
                                  cfg.get("folder_name", "certeza-vault"), on_refresh=on_refresh, transport=transport)
    if tipo == "servidor":
        return ServidorBackend(cfg.get("url", ""), cfg.get("clave", ""), transport=transport)
    raise BackendError(i18n.t("nube.lib.backend_desconocido", tipo=tipo))


def _guardar_refresh(viejo: str, nuevo: str) -> None:
    from . import config as cf  # perezoso: config no depende de backends

    try:
        cf.persist_refresh_token(viejo, nuevo)
    except (cf.ConfigError, OSError):
        pass


def backend_from_config(cfg: dict, transport=None, on_refresh=_guardar_refresh):
    primario = _uno(cfg, transport, on_refresh)
    espejos = cfg.get("espejos") or []
    if not espejos and not cfg.get("avisos_espejos"):
        return primario
    destinos, nombres, avisos = [], [], list(cfg.get("avisos_espejos") or [])
    for i, e in enumerate(espejos):
        nombre = e.get("nombre") or f"{i + 1} ({e.get('backend', 'github')})"
        try:
            destinos.append(_uno(e, transport, on_refresh))
            nombres.append(nombre)
        except _politica().politica_ErrorRed:
            avisos.append(f"espejo {nombre}: bloqueado por la politica de privacidad; se omite")
        except (BackendError, KeyError) as exc:
            avisos.append(f"espejo {nombre}: configuracion incompleta ({type(exc).__name__}); se omite")
    return MirrorBackend(primario, destinos, nombres, avisos)
