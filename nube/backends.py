"""Backends de almacenamiento: GitHub Releases (por defecto) y S3/Cloudflare R2.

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
import secrets
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple

MODELS_TAG = "memori-modelos"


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
            raise OfflineError(f"Sin conexion con la nube: {exc}") from exc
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
        return f"memori-proy-{rid}"

    def _repo_url(self, path: str = "") -> str:
        return f"{self.api}/repos/{self.repo}{path}"

    @_wrap_network
    def _release(self, tag: str, create: bool = False) -> dict | None:
        r = self._http.get(self._repo_url(f"/releases/tags/{urllib.parse.quote(tag, safe='')}"))
        if r.status_code == 200:
            return r.json()
        if r.status_code != 404:
            raise BackendError(f"GitHub {r.status_code} al leer la release {tag}: {r.text[:200]}")
        if not create:
            return None
        payload = {"tag_name": tag, "name": tag, "draft": False, "prerelease": False,
                   "body": "Almacen cifrado E2EE gestionado por memori (AES-256-GCM)."}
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
                raise BackendError(f"GitHub {r3.status_code} al crear la release {tag}: {r3.text[:200]}")
        raise BackendError(f"GitHub {r2.status_code} al crear la release {tag}: {r2.text[:200]}")

    def _repo_is_empty(self) -> bool:
        r = self._http.get(self._repo_url("/commits"), params={"per_page": 1})
        return r.status_code == 409

    def _init_empty_repo(self) -> None:
        import base64

        content = base64.b64encode(b"# memori-vault\nAlmacen cifrado E2EE gestionado por memori.\n").decode("ascii")
        r = self._http.put(self._repo_url("/contents/README.md"), json={"message": "init memori-vault", "content": content})
        if r.status_code not in (200, 201):
            raise BackendError(f"GitHub {r.status_code} al inicializar el repositorio vacio: {r.text[:200]}")

    @_wrap_network
    def _assets(self, release: dict) -> list[dict]:
        out = []
        page = 1
        while True:
            r = self._http.get(self._repo_url(f"/releases/{release['id']}/assets"), params={"per_page": 100, "page": page})
            if r.status_code != 200:
                raise BackendError(f"GitHub {r.status_code} al listar assets: {r.text[:200]}")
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
            raise BackendError(f"GitHub {r.status_code} al descargar {asset.get('name')}")
        if dest is not None:
            dest.write_bytes(r.content)
        return r.content

    @staticmethod
    def _fetch(client, url: str, dest: Path | None) -> bytes:
        if dest is None:
            r = client.get(url)
            if r.status_code != 200:
                raise BackendError(f"Descarga fallida ({r.status_code})")
            return r.content
        with client.stream("GET", url) as r:
            if r.status_code != 200:
                raise BackendError(f"Descarga fallida ({r.status_code})")
            with open(dest, "wb") as fh:
                for chunk in r.iter_bytes(chunk_size=1024 * 1024):
                    fh.write(chunk)
        return b""

    def get(self, rid: str, name: str) -> bytes:
        _, asset = self._find(self.tag_for(rid), name)
        if asset is None:
            raise NotFound(f"No existe {name} en {self.tag_for(rid)}")
        return self._download(asset)

    @_wrap_network
    def _upload(self, release: dict, name: str, content, size: int) -> dict:
        raw = release.get("upload_url", "")
        base = raw.split("{", 1)[0] if raw else f"{self.upload_base}/repos/{self.repo}/releases/{release['id']}/assets"
        r = self._http.post(f"{base}?name={urllib.parse.quote(name, safe='')}", content=content,
                            headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)})
        if r.status_code == 422:
            raise AlreadyExists(f"Ya existe {name}")
        if r.status_code != 201:
            raise BackendError(f"GitHub {r.status_code} al subir {name}: {r.text[:200]}")
        data = r.json()
        if int(data.get("size", -1)) != size:
            raise BackendError(f"GitHub guardo {data.get('size')} bytes de {name}; se esperaban {size}")
        return data

    def put_new(self, rid: str, name: str, data: bytes) -> None:
        rel = self._release(self.tag_for(rid), create=True)
        assets = self._assets(rel)
        if any(a.get("name") == name for a in assets):
            raise AlreadyExists(f"Ya existe {name}")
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
            raise BackendError(f"GitHub {r.status_code} al borrar un asset")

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
            raise BackendError(f"GitHub {r.status_code} al renombrar {tmp_name}")

    def get_model_file(self, carpeta: str, rel_path: str, dest: Path) -> None:
        name = self.model_name(carpeta, rel_path)
        _, asset = self._find(MODELS_TAG, name)
        if asset is None:
            raise NotFound(f"No existe el modelo {name} en la boveda")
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
                raise BackendError(f"S3 {r.status_code} al listar {prefix}: {r.text[:200]}")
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
            raise NotFound(f"No existe {name}")
        if r.status_code != 200:
            raise BackendError(f"S3 {r.status_code} al leer {name}")
        return r.content

    def put_new(self, rid: str, name: str, data: bytes) -> None:
        key = self.key_for(rid, name)
        r = self._request("PUT", key, data=data, extra={"if-none-match": "*", "content-type": "application/octet-stream"})
        if r.status_code == 412:
            raise AlreadyExists(f"Ya existe {name}")
        if r.status_code in (400, 501) and "NotImplemented" in r.text:
            # Backend S3 sin escritura condicional: se comprueba antes (los nombres llevan sello aleatorio).
            head = self._request("HEAD", key)
            if head.status_code == 200:
                raise AlreadyExists(f"Ya existe {name}")
            if head.status_code != 404:
                raise BackendError(f"S3 {head.status_code} al comprobar {name} antes de subir")
            r = self._request("PUT", key, data=data, extra={"content-type": "application/octet-stream"})
        if r.status_code not in (200, 201):
            raise BackendError(f"S3 {r.status_code} al subir {name}: {r.text[:200]}")

    def delete(self, rid: str, name: str) -> None:
        r = self._request("DELETE", self.key_for(rid, name))
        if r.status_code not in (200, 204, 404):
            raise BackendError(f"S3 {r.status_code} al borrar {name}")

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
            raise BackendError(f"S3 {r.status_code} al subir {name}")

    @_wrap_network
    def get_model_file(self, carpeta: str, rel_path: str, dest: Path) -> None:
        name = f"{carpeta}/{rel_path}"
        cpath = self.canonical_path(f"modelos/{name}")
        headers = self.sign("GET", cpath, [], hashlib.sha256(b"").hexdigest())
        with self._http.stream("GET", self._url(cpath, []), headers=headers) as r:
            if r.status_code == 404:
                raise NotFound(f"No existe el modelo {name} en la boveda")
            if r.status_code != 200:
                raise BackendError(f"S3 {r.status_code} al descargar {name}")
            with open(dest, "wb") as fh:
                for chunk in r.iter_bytes(chunk_size=1024 * 1024):
                    fh.write(chunk)


def aviso_r2(endpoint: str) -> str:
    """Aviso para endpoints de Cloudflare R2: la comprobacion de privacidad no ve r2.dev ni dominios propios."""
    host = (urllib.parse.urlparse(endpoint or "").hostname or "").lower()
    if host.endswith(".r2.cloudflarestorage.com"):
        return ("R2: la comprobacion de privacidad solo cubre la API S3; el acceso publico por r2.dev o por un "
                "dominio propio no se comprueba. Revisa en el panel de Cloudflare que el acceso publico del bucket "
                "este desactivado.")
    return ""


def backend_from_config(cfg: dict, transport=None):
    if cfg.get("backend", "github") == "github":
        return GitHubBackend(cfg["repo"], cfg["token"], cfg.get("api_base", "https://api.github.com"),
                             cfg.get("upload_base", "https://uploads.github.com"), transport=transport)
    return S3Backend(cfg["endpoint"], cfg["bucket"], cfg["access_key"], cfg["secret_key"],
                     cfg.get("region", "auto"), cfg.get("session_token", ""), transport=transport)
