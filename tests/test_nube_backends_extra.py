"""Backends nuevos de la nube: carpeta sincronizada, Google Drive (API REST v3) y espejo simultaneo."""
from __future__ import annotations

import hashlib
import base64
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import httpx
import pytest

import nube
import registro
from conftest import crear_proyecto, nota
from fakes import FakeBackend
from nube import backends as bk
from nube import config as cf
from nube import gdrive_auth
from nube import sincro as ns

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def cfg():
    return {"backend": "github", "repo": "u/vault", "token": "t", "key": nube.generate_key_b64()}


def _maquina(monkeypatch, tmp_path, nombre: str) -> None:
    monkeypatch.setenv("CERTEZA_PROYECTOS", str(tmp_path / f"registro-{nombre}.json"))


def _vincular(monkeypatch, tmp_path, rid: str, nombre: str = "B") -> Path:
    _maquina(monkeypatch, tmp_path, nombre)
    b = tmp_path / nombre
    (b / "memoria").mkdir(parents=True)
    registro.asignar_remote_id(b, preferido=rid)
    return b


def _junction(destino: Path, enlace: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(destino), str(enlace))
    else:
        os.symlink(destino, enlace, target_is_directory=True)


# =====================================================================
# FolderBackend
# =====================================================================
def test_carpeta_ciclo_completo(tmp_path):
    be = bk.FolderBackend(tmp_path / "boveda")
    (tmp_path / "boveda").mkdir()
    assert be.list_project("p1") == [] and be.visibility() == "privado"
    be.put_new("p1", "r-1.mem.enc", b"cifrado-1")
    be.put_new("p1", "latest.mem.enc", b"xx")
    assert (tmp_path / "boveda" / "proyectos" / "p1" / "r-1.mem.enc").read_bytes() == b"cifrado-1"
    assert be.list_project("p1") == [bk.RemoteObj("latest.mem.enc", 2), bk.RemoteObj("r-1.mem.enc", 9)]
    assert be.get("p1", "r-1.mem.enc") == b"cifrado-1"
    with pytest.raises(bk.AlreadyExists):
        be.put_new("p1", "r-1.mem.enc", b"otra cosa")
    assert be.get("p1", "r-1.mem.enc") == b"cifrado-1", "nunca sobrescribe"
    be.delete("p1", "r-1.mem.enc")
    be.delete("p1", "r-1.mem.enc")  # idempotente, como GitHub y S3
    with pytest.raises(bk.NotFound):
        be.get("p1", "r-1.mem.enc")
    assert not any(p.name.endswith(".part") for p in (tmp_path / "boveda").rglob("*")), "sin temporales"


def test_carpeta_ignora_temporales_y_copias_de_conflicto(tmp_path):
    raiz = tmp_path / "b"
    d = raiz / "proyectos" / "p"
    d.mkdir(parents=True)
    (d / "r-1.mem.enc").write_bytes(b"a")
    (d / ".abc.part").write_bytes(b"a medias")
    (d / "r-1 (1).mem.enc").write_bytes(b"copia de conflicto del cliente de sincronizacion")
    assert [o.name for o in bk.FolderBackend(raiz).list_project("p")] == ["r-1.mem.enc"]


def test_carpeta_desconectada_es_sin_red(tmp_path):
    be = bk.FolderBackend(tmp_path / "usb-desconectado")
    for llamada in (lambda: be.list_project("p"), lambda: be.put_new("p", "r-1.mem.enc", b"x"), be.visibility):
        with pytest.raises(bk.OfflineError):
            llamada()


def test_carpeta_rechaza_ruta_relativa():
    with pytest.raises(bk.BackendError):
        bk.FolderBackend("relativa/boveda")


def test_carpeta_sin_enlaces_duros_sigue_siendo_exclusiva(tmp_path, monkeypatch):
    (tmp_path / "b").mkdir()
    be = bk.FolderBackend(tmp_path / "b")

    def sin_link(*a, **kw):
        raise OSError(1, "enlaces no admitidos en este sistema de archivos")

    monkeypatch.setattr(bk.os, "link", sin_link)
    be.put_new("p", "r-1.mem.enc", b"uno")
    with pytest.raises(bk.AlreadyExists):
        be.put_new("p", "r-1.mem.enc", b"dos")
    assert be.get("p", "r-1.mem.enc") == b"uno"
    assert [p.name for p in (tmp_path / "b" / "proyectos" / "p").iterdir()] == ["r-1.mem.enc"]


def test_carpeta_carrera_entre_hilos_solo_gana_uno(tmp_path):
    (tmp_path / "b").mkdir()
    be = bk.FolderBackend(tmp_path / "b")
    resultados: list[str] = []
    barrera = threading.Barrier(8)

    def subir(i: int):
        barrera.wait()
        try:
            be.put_new("p", "r-carrera.mem.enc", f"hilo-{i}".encode())
            resultados.append("ok")
        except bk.AlreadyExists:
            resultados.append("existe")

    hilos = [threading.Thread(target=subir, args=(i,)) for i in range(8)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert resultados.count("ok") == 1 and resultados.count("existe") == 7
    assert be.get("p", "r-carrera.mem.enc").startswith(b"hilo-")


@pytest.mark.parametrize("rid,name", [
    ("..", "r-1.mem.enc"), ("a/b", "r-1.mem.enc"), ("a\\b", "r-1.mem.enc"), ("CON", "r-1.mem.enc"),
    ("p", "../fuera.mem.enc"), ("p", "..\\fuera.mem.enc"), ("p", "nul.txt"), ("p", "x:flujo"), ("p", ""),
    ("p", ".oculto"), ("p", "acaba-en-punto."), ("p", "C:\\Windows\\x"),
])
def test_carpeta_bloquea_path_traversal(tmp_path, rid, name):
    raiz = tmp_path / "b"
    raiz.mkdir()
    be = bk.FolderBackend(raiz)
    for llamada in (lambda: be.put_new(rid, name, b"x"), lambda: be.get(rid, name), lambda: be.delete(rid, name)):
        with pytest.raises(bk.BackendError) as exc:
            llamada()
        assert not isinstance(exc.value, bk.NotFound)
    assert not any(tmp_path.glob("fuera*")) and not list((tmp_path).glob("*.mem.enc"))


def test_carpeta_bloquea_junction_o_enlace_fuera_de_la_raiz(tmp_path):
    raiz, fuera = tmp_path / "b", tmp_path / "fuera"
    (raiz / "proyectos").mkdir(parents=True)
    fuera.mkdir()
    (fuera / "r-1.mem.enc").write_bytes(b"ajeno")
    _junction(fuera, raiz / "proyectos" / "p")
    be = bk.FolderBackend(raiz)
    with pytest.raises(bk.BackendError):
        be.put_new("p", "r-2.mem.enc", b"x")
    with pytest.raises(bk.BackendError):
        be.get("p", "r-1.mem.enc")
    with pytest.raises(bk.BackendError):
        be.list_project("p")
    with pytest.raises(bk.BackendError):
        be.delete("p", "r-1.mem.enc")
    assert sorted(p.name for p in fuera.iterdir()) == ["r-1.mem.enc"], "nada escrito ni borrado fuera"


def test_carpeta_modelos_copia_atomica_y_sin_traversal(tmp_path):
    raiz = tmp_path / "b"
    raiz.mkdir()
    be = bk.FolderBackend(raiz)
    src = tmp_path / "model.onnx"
    src.write_bytes(b"onnx" * 1000)
    be.put_model_file("bge-m3", "onnx/model.onnx", src)
    src.write_bytes(b"version-2")
    be.put_model_file("bge-m3", "onnx/model.onnx", src)  # los modelos si se reemplazan
    dest = tmp_path / "bajado.onnx"
    be.get_model_file("bge-m3", "onnx/model.onnx", dest)
    assert dest.read_bytes() == b"version-2"
    assert (raiz / "modelos" / "bge-m3" / "onnx" / "model.onnx").exists()
    with pytest.raises(bk.NotFound):
        be.get_model_file("bge-m3", "onnx/otro.onnx", dest)
    with pytest.raises(bk.BackendError):
        be.put_model_file("bge-m3", "../../fuera.onnx", src)
    assert not (tmp_path / "fuera.onnx").exists()


def test_carpeta_integracion_e2ee_subir_y_bajar(tmp_path, monkeypatch, cfg):
    raiz = tmp_path / "Drive" / "certeza-vault"
    raiz.mkdir(parents=True)
    be = bk.FolderBackend(raiz)
    _maquina(monkeypatch, tmp_path, "A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "tarifas.md", "Envio urgente: 14,50 EUR.", name="tarifas")
    res = ns.sync(a, "push", cfg=cfg, backend=be)
    assert res["accion"] == "subido", res
    rid = registro.remote_id_de(a)
    blobs = list((raiz / "proyectos" / rid).iterdir())
    assert len(blobs) == 1 and b"14,50" not in blobs[0].read_bytes(), "en la carpeta solo hay datos cifrados"
    b = _vincular(monkeypatch, tmp_path, rid)
    res_b = ns.sync(b, "pull", cfg=cfg, backend=bk.FolderBackend(raiz))
    assert res_b["accion"] == "bajado", res_b
    assert "14,50" in (b / "memoria" / "notas" / "tarifas.md").read_text(encoding="utf-8")


# =====================================================================
# Google Drive falso (API v3 + OAuth) sobre httpx.MockTransport
# =====================================================================
CARPETA = "application/vnd.google-apps.folder"


class FakeDrive:
    def __init__(self, page_size: int = 2, expires_in: int = 3600):
        self.files: dict[str, dict] = {}
        self.perms: dict[str, list[dict]] = {}
        self.refresh_valido = "rt-inicial"
        self.validos: set[str] = set()
        self.expires_in = expires_in
        self.rotar_a = ""
        self.renovaciones = 0
        self.page_size = page_size
        self.n = 0
        self.offline = False
        self.antes_de_crear = None  # callback(meta) para simular otra subida simultanea
        self.sesiones: dict[str, dict] = {}
        self.error_500_eco = False
        self.peticiones: list[httpx.Request] = []

    def transport(self):
        return httpx.MockTransport(self.handle)

    def _nuevo(self, name, parent, data=b"", mime="application/octet-stream") -> dict:
        self.n += 1
        f = {"id": f"id{self.n:04d}{secrets.token_hex(2)}", "name": name, "parents": [parent], "mimeType": mime,
             "data": data, "createdTime": f"2026-12-10T{self.n:06d}"}
        self.files[f["id"]] = f
        return f

    @staticmethod
    def _pub(f):
        return {"id": f["id"], "name": f["name"], "size": str(len(f["data"])), "createdTime": f["createdTime"],
                "shared": bool(f.get("shared"))}

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.peticiones.append(req)
        if self.offline:
            raise httpx.ConnectError("sin red", request=req)
        if req.url.host == "oauth2.googleapis.com":
            form = urllib.parse.parse_qs(req.content.decode())
            if form.get("grant_type") == ["refresh_token"]:
                if form["refresh_token"][0] != self.refresh_valido:
                    return httpx.Response(400, json={"error": "invalid_grant", "eco": form["refresh_token"][0]})
                self.renovaciones += 1
                tok = f"at-{self.renovaciones}-{secrets.token_hex(4)}"
                self.validos = {tok}
                body = {"access_token": tok, "expires_in": self.expires_in}
                if self.rotar_a:
                    body["refresh_token"], self.refresh_valido, self.rotar_a = self.rotar_a, self.rotar_a, ""
                return httpx.Response(200, json=body)
            return httpx.Response(200, json={"access_token": "at-alta", "expires_in": 3600,
                                             "refresh_token": "rt-de-alta", "eco": dict(form)})
        auth = req.headers.get("authorization", "")
        if self.error_500_eco:
            return httpx.Response(500, text=f"fallo interno, peticion: {auth}")
        if auth.removeprefix("Bearer ") not in self.validos:
            return httpx.Response(401, json={"error": {"code": 401, "status": "UNAUTHENTICATED"}})
        path, p = req.url.path, dict(req.url.params)
        if path == "/drive/v3/about":
            return httpx.Response(200, json={"user": {"permissionId": "perm-123"}})
        if path == "/drive/v3/files" and req.method == "GET":
            return self._listar(p)
        if path == "/drive/v3/files" and req.method == "POST":
            meta = json.loads(req.content)
            f = self._nuevo(meta["name"], meta["parents"][0], mime=meta.get("mimeType", ""))
            return httpx.Response(200, json={"id": f["id"]})
        if path == "/upload/drive/v3/files" and p.get("uploadType") == "multipart":
            frontera = req.headers["content-type"].split("boundary=", 1)[1].encode()
            partes = [x for x in req.content.split(b"--" + frontera) if x.strip(b"\r\n-")]
            cuerpos = []
            for parte in partes:
                cuerpo = parte.split(b"\r\n\r\n", 1)[1]
                cuerpos.append(cuerpo[:-2] if cuerpo.endswith(b"\r\n") else cuerpo)
            meta = json.loads(cuerpos[0])
            if self.antes_de_crear:
                cb, self.antes_de_crear = self.antes_de_crear, None
                cb(meta)
            return httpx.Response(200, json=self._pub(self._nuevo(meta["name"], meta["parents"][0], cuerpos[1])))
        if path == "/upload/drive/v3/files" and p.get("uploadType") == "resumable" and req.method == "POST":
            sid = secrets.token_hex(4)
            self.sesiones[sid] = {"meta": json.loads(req.content), "data": b""}
            return httpx.Response(200, headers={"Location": f"https://www.googleapis.com/upload/drive/v3/files?"
                                                            f"uploadType=resumable&upload_id={sid}"})
        if path == "/upload/drive/v3/files" and req.method == "PUT":
            s = self.sesiones[p["upload_id"]]
            m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", req.headers["content-range"])
            s["data"] += req.content
            if m and int(m.group(2)) + 1 < int(m.group(3)):
                return httpx.Response(308, headers={"Range": f"bytes=0-{len(s['data']) - 1}"})
            f = self._nuevo(s["meta"]["name"], s["meta"]["parents"][0], s["data"])
            return httpx.Response(200, json=self._pub(f))
        m = re.fullmatch(r"/drive/v3/files/([^/]+)(/permissions)?", path)
        if m:
            fid = m.group(1)
            if fid not in self.files:
                return httpx.Response(404, json={"error": {"code": 404}})
            if m.group(2):
                return httpx.Response(200, json={"permissions": self.perms.get(fid, [{"type": "user", "role": "owner"}])})
            if req.method == "DELETE":
                del self.files[fid]
                return httpx.Response(204)
            if req.method == "PATCH":
                self.files[fid]["name"] = json.loads(req.content)["name"]
                return httpx.Response(200, json={"id": fid})
            if p.get("alt") == "media":
                return httpx.Response(200, content=self.files[fid]["data"])
        return httpx.Response(400, json={"error": {"code": 400, "errors": [{"reason": "noImplementado"}]}})

    def _listar(self, p: dict) -> httpx.Response:
        q = p["q"]
        nombre = re.search(r"name = '((?:[^'\\]|\\.)*)'", q)
        padre = re.search(r"'([^']+)' in parents", q)
        out = [f for f in self.files.values() if (not padre or f["parents"][0] == padre.group(1))
               and (not nombre or f["name"] == nombre.group(1))]
        if f"mimeType = '{CARPETA}'" in q:
            out = [f for f in out if f["mimeType"] == CARPETA]
        if f"mimeType != '{CARPETA}'" in q:
            out = [f for f in out if f["mimeType"] != CARPETA]
        out.sort(key=lambda f: f["createdTime"])
        ini = int(p.get("pageToken") or 0)
        pagina = out[ini:ini + self.page_size]
        body = {"files": [self._pub(f) for f in pagina]}
        if ini + self.page_size < len(out):
            body["nextPageToken"] = str(ini + self.page_size)
        return httpx.Response(200, json=body)

    def nombres(self, parent_name: str) -> list[str]:
        pid = next(f["id"] for f in self.files.values() if f["name"] == parent_name)
        return sorted(f["name"] for f in self.files.values() if f["parents"][0] == pid)


def _drive(fake: FakeDrive, **kw) -> bk.GoogleDriveBackend:
    return bk.GoogleDriveBackend("cliente.apps.googleusercontent.com", fake.refresh_valido,
                                 transport=fake.transport(), **kw)


def test_gdrive_crea_carpeta_sube_lista_paginado_y_baja():
    fake = FakeDrive(page_size=2)
    be = _drive(fake)
    assert be.list_project("p1") == [] and not fake.files, "listar no crea carpetas"
    for i in range(5):
        be.put_new("p1", f"r-{i}.mem.enc", f"blob-{i}".encode())
    carpeta = next(f for f in fake.files.values() if f["name"] == "certeza-proy-p1")
    assert carpeta["parents"] == ["appDataFolder"] and carpeta["mimeType"] == CARPETA
    assert [o.name for o in be.list_project("p1")] == [f"r-{i}.mem.enc" for i in range(5)]
    assert be.list_project("p1")[0].size == 6
    assert be.get("p1", "r-3.mem.enc") == b"blob-3"
    assert any(r.url.params.get("pageToken") for r in fake.peticiones), "sigue la paginacion"
    with pytest.raises(bk.NotFound):
        be.get("p1", "no-existe.mem.enc")
    with pytest.raises(bk.AlreadyExists):
        be.put_new("p1", "r-0.mem.enc", b"otra")
    be.delete("p1", "r-0.mem.enc")
    be.delete("p1", "r-0.mem.enc")
    assert "r-0.mem.enc" not in [o.name for o in be.list_project("p1")]


def test_gdrive_renueva_el_acceso_al_caducar_y_ante_401():
    fake = FakeDrive()
    t = [1000.0]
    be = _drive(fake, now=lambda: t[0])
    be.put_new("p", "r-1.mem.enc", b"a")
    assert fake.renovaciones == 1
    t[0] += 3600 - 30  # faltan menos de 60 s
    be.list_project("p")
    assert fake.renovaciones == 2
    fake.validos = set()  # Google revoca el acceso antes de tiempo
    assert be.get("p", "r-1.mem.enc") == b"a"
    assert fake.renovaciones == 3


def test_gdrive_refresh_token_rotado_se_guarda_en_nube_json(entorno_aislado):
    cf.save_persisted({"backend": "gdrive", "client_id": "c", "refresh_token": "rt-inicial",
                       "key": nube.generate_key_b64(),
                       "espejos": [{"backend": "gdrive", "client_id": "c", "refresh_token": "rt-inicial",
                                    "root_mode": "folder"}]})
    fake = FakeDrive()
    fake.rotar_a = "rt-nuevo"
    be = bk.backend_from_config(cf.load_persisted(), transport=fake.transport())
    be.list_project("p")
    guardado = cf.load_persisted()
    assert guardado["refresh_token"] == "rt-nuevo" and guardado["espejos"][0]["refresh_token"] == "rt-nuevo"


def test_gdrive_put_new_en_carrera_deja_un_solo_ganador():
    fake = FakeDrive()
    be = _drive(fake)
    be.put_new("p", "r-0.mem.enc", b"base")

    def otro_equipo(meta):
        # El otro equipo sube el mismo nombre justo antes: su archivo es mas antiguo y gana.
        fake._nuevo(meta["name"], meta["parents"][0], b"del otro equipo")

    fake.antes_de_crear = otro_equipo
    with pytest.raises(bk.AlreadyExists):
        be.put_new("p", "r-1.mem.enc", b"mio")
    mismos = [f for f in fake.files.values() if f["name"] == "r-1.mem.enc"]
    assert len(mismos) == 1 and mismos[0]["data"] == b"del otro equipo", "el perdedor retira su duplicado"
    assert be.get("p", "r-1.mem.enc") == b"del otro equipo"


def test_gdrive_nombres_repetidos_se_leen_y_borran_de_forma_determinista():
    fake = FakeDrive()
    be = _drive(fake)
    be.put_new("p", "r-1.mem.enc", b"primero")
    pid = next(f["id"] for f in fake.files.values() if f["name"] == "certeza-proy-p")
    fake._nuevo("r-1.mem.enc", pid, b"duplicado posterior")
    assert be.list_project("p") == [bk.RemoteObj("r-1.mem.enc", 7)]
    assert be.get("p", "r-1.mem.enc") == b"primero"
    be.delete("p", "r-1.mem.enc")
    assert not [f for f in fake.files.values() if f["name"] == "r-1.mem.enc"], "borra todos los duplicados"


def test_gdrive_carpetas_duplicadas_eligen_la_mas_antigua():
    fake = FakeDrive()
    vieja = fake._nuevo("certeza-proy-p", "appDataFolder", mime=CARPETA)
    fake._nuevo("certeza-proy-p", "appDataFolder", mime=CARPETA)
    fake._nuevo("r-1.mem.enc", vieja["id"], b"en la vieja")
    assert _drive(fake).get("p", "r-1.mem.enc") == b"en la vieja"


def test_gdrive_visibilidad_privada_y_publica():
    fake = FakeDrive()
    assert _drive(fake).visibility() == "privado"
    assert not fake.peticiones, "appDataFolder es siempre privado: ni siquiera pregunta"
    carpeta = _drive(fake, root_mode="folder")
    assert carpeta.visibility() == "privado"
    carpeta.put_new("p", "r-1.mem.enc", b"x")
    raiz = next(f for f in fake.files.values() if f["name"] == "certeza-vault")
    assert raiz["parents"] == ["root"]
    assert carpeta.visibility() == "privado"
    fake.perms[raiz["id"]] = [{"type": "user", "role": "owner"}, {"type": "anyone", "role": "reader"}]
    assert carpeta.visibility() == "publico"
    fake.perms[raiz["id"]] = [{"type": "domain", "role": "reader"}]
    assert carpeta.visibility() == "interno"
    # Compartir solo la subcarpeta del proyecto tambien se detecta.
    del fake.perms[raiz["id"]]
    sub = next(f for f in fake.files.values() if f["name"] == "certeza-proy-p")
    sub["shared"] = True
    fake.perms[sub["id"]] = [{"type": "anyone", "role": "reader"}]
    assert carpeta.visibility() == "publico"


def test_gdrive_modelos_por_trozos(tmp_path, monkeypatch):
    monkeypatch.setattr(bk, "_TROZO", 256)
    fake = FakeDrive()
    be = _drive(fake)
    src = tmp_path / "model.onnx"
    src.write_bytes(os.urandom(1000))
    be.put_model_file("bge-m3", "onnx/model.onnx", src)
    puts = [r for r in fake.peticiones if r.method == "PUT"]
    assert len(puts) == 4 and puts[0].headers["content-range"] == "bytes 0-255/1000"
    nuevo = os.urandom(300)
    src.write_bytes(nuevo)
    be.put_model_file("bge-m3", "onnx/model.onnx", src)
    assert fake.nombres("certeza-modelos") == ["bge-m3__onnx__model.onnx"], "sin version vieja ni temporales"
    dest = tmp_path / "bajado"
    be.get_model_file("bge-m3", "onnx/model.onnx", dest)
    assert dest.read_bytes() == nuevo
    with pytest.raises(bk.NotFound):
        be.get_model_file("bge-m3", "otro.onnx", dest)


def test_gdrive_sin_red_es_offline():
    fake = FakeDrive()
    fake.offline = True
    be = _drive(fake)
    for llamada in (lambda: be.list_project("p"), lambda: be.put_new("p", "r.mem.enc", b"x"),
                    lambda: be.get("p", "r.mem.enc")):
        with pytest.raises(bk.OfflineError):
            llamada()


def test_gdrive_errores_sin_tokens():
    fake = FakeDrive()
    be = _drive(fake)
    be.list_project("p")
    acceso = next(iter(fake.validos))
    fake.error_500_eco = True
    with pytest.raises(bk.BackendError) as exc:
        be.list_project("p")
    assert acceso not in str(exc.value) and "Bearer" not in str(exc.value) and "500" in str(exc.value)
    mala = bk.GoogleDriveBackend("c", "rt-robado-secreto", transport=FakeDrive().transport())
    with pytest.raises(bk.BackendError) as exc2:
        mala.list_project("p")
    assert "rt-robado-secreto" not in str(exc2.value) and "invalid_grant" in str(exc2.value)
    fake.offline = True
    with pytest.raises(bk.OfflineError) as exc3:
        be.list_project("p")
    assert acceso not in str(exc3.value)


def test_gdrive_integracion_e2ee(tmp_path, monkeypatch, cfg):
    fake = FakeDrive()
    _maquina(monkeypatch, tmp_path, "A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "clave.md", "El almacen abre a las 7:30.", name="clave")
    assert ns.sync(a, "push", cfg=cfg, backend=_drive(fake))["accion"] == "subido"
    assert all(b"7:30" not in f["data"] for f in fake.files.values())
    b = _vincular(monkeypatch, tmp_path, registro.remote_id_de(a))
    assert ns.sync(b, "pull", cfg=cfg, backend=_drive(fake))["accion"] == "bajado"
    assert "7:30" in (b / "memoria" / "notas" / "clave.md").read_text(encoding="utf-8")


# =====================================================================
# Alta OAuth (PKCE)
# =====================================================================
def _capturar_url(avisos: list[str]) -> dict:
    url = next(a for a in avisos if "accounts.google.com" in a).split("\n")[-1]
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}


def test_alta_gdrive_pegando_la_direccion_y_pkce():
    fake = FakeDrive()
    fake.validos = {"at-alta"}
    avisos: list[str] = []

    def pedir(_):
        q = _capturar_url(avisos)
        return f"http://127.0.0.1:1/?state={q['state']}&code=codigo-1&scope=x"

    alta = gdrive_auth.alta_interactiva("cliente", "", "appDataFolder", abrir_navegador=False, pedir=pedir,
                                        avisar=avisos.append, transport=fake.transport())
    assert alta["refresh_token"] == "rt-de-alta" and alta["cuenta_drive"] == "perm-123"
    q = _capturar_url(avisos)
    assert q["scope"] == gdrive_auth.SCOPE_APPDATA and q["code_challenge_method"] == "S256"
    canje = next(r for r in fake.peticiones if r.url.host == "oauth2.googleapis.com")
    form = {k: v[0] for k, v in urllib.parse.parse_qs(canje.content.decode()).items()}
    reto = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
    assert reto == q["code_challenge"] and form["code"] == "codigo-1" and "client_secret" not in form
    assert not any("rt-de-alta" in a for a in avisos), "nunca se imprime un token"


def test_alta_gdrive_por_el_servidor_local(monkeypatch):
    fake = FakeDrive()
    fake.validos = {"at-alta"}

    def navegador(url):
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
        destino = f"{q['redirect_uri']}/?code=codigo-2&state={q['state']}"

        def visitar():
            try:
                urllib.request.urlopen(f"{q['redirect_uri']}/favicon.ico", timeout=5)
            except urllib.error.HTTPError:
                pass  # se ignora: no es la respuesta de Google
            urllib.request.urlopen(destino, timeout=5).read()

        threading.Thread(target=visitar, daemon=True).start()
        return True

    monkeypatch.setattr(gdrive_auth.webbrowser, "open", navegador)
    alta = gdrive_auth.alta_interactiva("cliente", "secreto-cliente", "folder", espera_s=10,
                                        pedir=lambda _: pytest.fail("no debe pedir pegar"), avisar=lambda _: None,
                                        transport=fake.transport())
    assert alta["refresh_token"] == "rt-de-alta"
    canje = next(r for r in fake.peticiones if r.url.host == "oauth2.googleapis.com")
    assert b"code=codigo-2" in canje.content and b"client_secret=secreto-cliente" in canje.content


def test_alta_gdrive_rechaza_state_ajeno():
    with pytest.raises(bk.BackendError):
        gdrive_auth.codigo_de("http://127.0.0.1:5/?code=x&state=otro", "mio")
    with pytest.raises(bk.BackendError):
        gdrive_auth.codigo_de("http://127.0.0.1:5/?error=access_denied&state=mio", "mio")
    with pytest.raises(bk.BackendError):
        gdrive_auth.codigo_de("http://127.0.0.1:5/?code=ATAQUE", "mio")  # sin state no vale
    assert gdrive_auth.codigo_de("  4/abc  ", "mio") == "4/abc"


# =====================================================================
# MirrorBackend
# =====================================================================
def test_espejo_sube_lo_mismo_a_los_dos_destinos(tmp_path, monkeypatch, cfg):
    gh, raiz = FakeBackend(), tmp_path / "Drive"
    raiz.mkdir()
    espejo = bk.MirrorBackend(gh, [bk.FolderBackend(raiz)], ["drive"])
    _maquina(monkeypatch, tmp_path, "A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "Dato uno.", name="x")
    res = ns.sync(a, "push", cfg=cfg, backend=espejo)
    assert res["accion"] == "subido" and not res.get("avisos"), res
    rid = registro.remote_id_de(a)
    carpeta = {p.name: p.read_bytes() for p in (raiz / "proyectos" / rid).iterdir()}
    assert carpeta == {n: d for (r, n), d in gh.objs.items() if r == rid}, "mismos blobs, cifrados una vez"


def test_espejo_caido_avisa_y_sincronizar_lo_pone_al_dia(tmp_path, monkeypatch, cfg):
    gh, drive = FakeBackend(), FakeBackend()
    drive.offline = True
    _maquina(monkeypatch, tmp_path, "A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "Dato uno.", name="x")
    res = ns.sync(a, "push", cfg=cfg, backend=bk.MirrorBackend(gh, [drive], ["drive"]))
    assert res["codigo"] == nube.OK and res["accion"] == "subido"
    assert any("espejo drive" in av for av in res["avisos"]), res
    rid = registro.remote_id_de(a)
    assert gh.revs(rid) and not drive.revs(rid)
    drive.offline = False
    rep = bk.MirrorBackend(gh, [drive], ["drive"]).reconciliar(rid)
    assert rep["copiados"]["drive"] == 1 and not rep["errores"]
    assert drive.objs == gh.objs


def test_espejo_auto_cura_al_subir(tmp_path, monkeypatch, cfg):
    gh, drive = FakeBackend(), FakeBackend()
    _maquina(monkeypatch, tmp_path, "A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "Uno.", name="x")
    ns.sync(a, "push", cfg=cfg, backend=gh)  # antes de existir el espejo
    nota(a, "y.md", "Dos.", name="y")
    ns.sync(a, "push", cfg=cfg, backend=bk.MirrorBackend(gh, [drive], ["drive"]))
    rid = registro.remote_id_de(a)
    assert drive.revs(rid) == gh.revs(rid) and len(gh.revs(rid)) >= 1


def test_espejo_lee_del_espejo_si_el_principal_cae(tmp_path, monkeypatch, cfg):
    gh, drive = FakeBackend(), FakeBackend()
    _maquina(monkeypatch, tmp_path, "A")
    a = crear_proyecto(tmp_path, "A")
    nota(a, "x.md", "Horario de 9 a 14.", name="x")
    ns.sync(a, "push", cfg=cfg, backend=bk.MirrorBackend(gh, [drive], ["drive"]))
    gh.offline = True
    b = _vincular(monkeypatch, tmp_path, registro.remote_id_de(a))
    res = ns.sync(b, "pull", cfg=cfg, backend=bk.MirrorBackend(gh, [drive], ["drive"]))
    assert res["accion"] == "bajado", res
    assert any("se leyo del espejo drive" in av for av in res["avisos"])
    assert "9 a 14" in (b / "memoria" / "notas" / "x.md").read_text(encoding="utf-8")


def test_espejo_publico_frena_la_subida_en_todos(tmp_path, monkeypatch, cfg):
    gh, drive = FakeBackend(), FakeBackend(visibilidad="publico")
    _maquina(monkeypatch, tmp_path, "A")
    a = crear_proyecto(tmp_path, "A")
    res = ns.sync(a, "push", cfg=cfg, backend=bk.MirrorBackend(gh, [drive], ["drive"]))
    assert res["accion"] == "boveda_no_privada" and not gh.objs and not drive.objs


def test_espejo_sin_verificar_no_recibe_datos_ni_entra_en_cache(tmp_path, monkeypatch, cfg):
    gh, drive = FakeBackend(), FakeBackend(visibilidad="desconocido")
    _maquina(monkeypatch, tmp_path, "A")
    a = crear_proyecto(tmp_path, "A")
    res = ns.sync(a, "push", cfg=cfg, backend=bk.MirrorBackend(gh, [drive], ["drive"]))
    assert res["accion"] == "subido" and gh.objs and not drive.objs
    assert any("drive" in av for av in res["avisos"])
    vis = json.loads((cf.config_dir() / "boveda-visibilidad.json").read_text(encoding="utf-8"))
    assert all(v["v"] != "privado" for v in vis.values()), "se vuelve a comprobar en la siguiente subida"
    # Y la reconciliacion tampoco le copia nada.
    rep = bk.MirrorBackend(gh, [drive], ["drive"]).reconciliar(registro.remote_id_de(a))
    assert "drive" in rep["errores"] and not drive.objs


def test_espejo_publico_no_recibe_modelos(tmp_path):
    gh, drive = FakeBackend(), FakeBackend(visibilidad="publico")
    drive.put_model_file = lambda *a: pytest.fail("un espejo publico no recibe nada")
    gh.put_model_file = lambda *a: None
    m = bk.MirrorBackend(gh, [drive], ["drive"])
    assert m.visibility() == "publico"
    m.put_model_file("bge", "x.onnx", tmp_path / "x.onnx")


def test_espejo_borra_en_todos_y_tolera_fallos(tmp_path):
    gh, drive = FakeBackend(), FakeBackend()
    m = bk.MirrorBackend(gh, [drive], ["drive"])
    m.put_new("p", "r-1.mem.enc", b"x")
    drive.offline = True
    m.delete("p", "r-1.mem.enc")
    assert not gh.objs and m.avisos
    gh.offline = True
    with pytest.raises(bk.OfflineError):
        m.put_new("p", "r-2.mem.enc", b"y")  # el fallo del principal se propaga


def test_espejo_reconciliacion_bidireccional(tmp_path):
    gh, raiz = FakeBackend(), tmp_path / "usb"
    raiz.mkdir()
    carpeta = bk.FolderBackend(raiz)
    gh.put_new("p", "r-a.mem.enc", b"A")
    carpeta.put_new("p", "r-b.mem.enc", b"B")
    rep = bk.MirrorBackend(gh, [carpeta], ["usb"]).reconciliar("p")
    assert rep["copiados"] == {"principal": 1, "usb": 1} and rep["total"] == 2
    assert gh.get("p", "r-b.mem.enc") == b"B" and carpeta.get("p", "r-a.mem.enc") == b"A"


def test_espejo_cache_de_privacidad_cambia_con_los_espejos():
    base = {"backend": "github", "repo": "u/v"}
    vid = cf.vault_id(base)
    assert cf.visibility_id(base, vid) == vid
    con = dict(base, espejos=[{"backend": "carpeta", "ruta": "/x"}])
    assert cf.vault_id(con) == vid, "anadir un espejo no rehace la vinculacion"
    assert cf.visibility_id(con, vid) != vid


# =====================================================================
# Configuracion, retrocompatibilidad y CLI
# =====================================================================
def test_nube_json_antiguo_sigue_igual(entorno_aislado, monkeypatch):
    clave = nube.generate_key_b64()
    viejo = {"backend": "github", "repo": "u/Vault", "key": clave}
    cf.config_file().parent.mkdir(parents=True, exist_ok=True)
    cf.config_file().write_text(json.dumps(viejo), encoding="utf-8")
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    efectiva = cf.require(cf.effective_config())
    be = bk.backend_from_config(efectiva)
    assert isinstance(be, bk.GitHubBackend) and "espejos" not in efectiva
    assert cf.vault_id(efectiva) == hashlib.sha256(b"github:u/vault").hexdigest()[:16]
    s3 = {"backend": "s3", "endpoint": "https://e.example/", "bucket": "/b/", "access_key": "a", "secret_key": "s"}
    assert cf.vault_id(s3) == hashlib.sha256(b"s3:https://e.example/b").hexdigest()[:16]
    assert isinstance(bk.backend_from_config(dict(s3, region="auto")), bk.S3Backend)
    assert json.loads(cf.config_file().read_text(encoding="utf-8")) == viejo, "no se migra ni se reescribe"


def test_tipo_es_sinonimo_de_backend_y_carpeta_valida(entorno_aislado, tmp_path):
    clave = nube.generate_key_b64()
    cf.config_file().parent.mkdir(parents=True, exist_ok=True)
    cf.config_file().write_text(json.dumps({"tipo": "carpeta", "ruta": str(tmp_path), "key": clave,
                                            "espejos": [{"tipo": "carpeta", "ruta": str(tmp_path / "b")}]}),
                                encoding="utf-8")
    efectiva = cf.require(cf.effective_config())
    assert efectiva["backend"] == "carpeta" and efectiva["espejos"][0]["backend"] == "carpeta"
    assert isinstance(bk.backend_from_config(efectiva), bk.MirrorBackend)
    with pytest.raises(cf.ConfigError):
        cf.require({"backend": "carpeta", "ruta": "relativa", "key": clave})
    with pytest.raises(cf.ConfigError):
        cf.save_persisted({"backend": "carpeta", "ruta": str(tmp_path), "espejos": [{"backend": "github", "token": "x"}]})


def test_espejo_incompleto_se_omite_sin_frenar_al_principal(tmp_path):
    efectiva = cf.require({"backend": "carpeta", "ruta": str(tmp_path), "key": nube.generate_key_b64(),
                           "espejos": [{"backend": "github", "repo": "u/v", "nombre": "gh"},
                                       {"backend": "carpeta", "ruta": str(tmp_path / "b")}]})
    assert len(efectiva["espejos"]) == 1 and "espejo gh" in efectiva["avisos_espejos"][0]
    be = bk.backend_from_config(efectiva)
    assert isinstance(be, bk.MirrorBackend) and len(be.espejos) == 1 and be.avisos


def _cli(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run([sys.executable, str(RAIZ / "certeza.py"), "nube", *args], cwd=RAIZ, env=e,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def test_cli_espejos_listar_sin_secretos_quitar_y_sincronizar(entorno_aislado, tmp_path):
    principal, usb = tmp_path / "principal", tmp_path / "usb"
    r = _cli("configurar", "--tipo", "carpeta", "--ruta", str(principal))
    assert r.returncode == 0, r.stdout + r.stderr
    r = _cli("espejo", "añadir", "--tipo", "carpeta", "--ruta", str(usb), "--nombre", "usb")
    assert r.returncode == 0, r.stdout + r.stderr
    r = _cli("espejo", "anadir", "--tipo", "carpeta", "--ruta", str(usb))
    assert r.returncode != 0 and "ya esta configurado" in r.stdout
    guardado = cf.load_persisted()
    guardado["espejos"] += [
        {"backend": "s3", "endpoint": "https://s3.example", "bucket": "b", "access_key": "AKIA-SECRETO-1",
         "secret_key": "s3-secreto-2"},
        {"backend": "gdrive", "client_id": "cid", "client_secret": "gsecreto-3", "refresh_token": "rt-secreto-4"},
        {"backend": "github", "repo": "u/espejo"},
    ]
    cf.save_persisted(guardado)
    r = _cli("espejo", "listar", env={"GITHUB_TOKEN": "ghp-secreto-5"})
    assert r.returncode == 0, r.stdout + r.stderr
    for secreto in ("AKIA-SECRETO-1", "s3-secreto-2", "gsecreto-3", "rt-secreto-4", "ghp-secreto-5", guardado["key"]):
        assert secreto not in r.stdout + r.stderr
    assert "usb" in r.stdout and "gdrive" in r.stdout and "u/espejo" in r.stdout
    for _ in range(3):
        assert _cli("espejo", "quitar", "2").returncode == 0
    assert [e.get("nombre") for e in cf.load_persisted()["espejos"]] == ["usb"]
    # Un blob que solo esta en el principal llega al espejo con `sincronizar`.
    (principal / "proyectos" / "mi-proy").mkdir(parents=True)
    (principal / "proyectos" / "mi-proy" / "r-1.mem.enc").write_bytes(b"cifrado")
    r = _cli("espejo", "sincronizar", "--id", "mi-proy")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (usb / "proyectos" / "mi-proy" / "r-1.mem.enc").read_bytes() == b"cifrado"
    assert _cli("espejo", "quitar", "usb").returncode == 0
    assert "espejos" not in cf.load_persisted()


def test_cli_espejo_requiere_principal_y_tipo(entorno_aislado, tmp_path):
    r = _cli("espejo", "anadir", "--tipo", "carpeta", "--ruta", str(tmp_path / "x"))
    assert r.returncode != 0 and "principal" in r.stdout
    assert _cli("configurar", "--tipo", "carpeta", "--ruta", str(tmp_path / "p")).returncode == 0
    r = _cli("espejo", "anadir")
    assert r.returncode != 0 and "--tipo" in r.stdout
    r = _cli("espejo", "sincronizar", "--todos")
    assert r.returncode != 0 and "No hay espejos" in r.stdout


def test_cli_estado_muestra_espejos_sin_secretos(entorno_aislado, tmp_path):
    assert _cli("configurar", "--tipo", "carpeta", "--ruta", str(tmp_path / "p")).returncode == 0
    guardado = cf.load_persisted()
    guardado["espejos"] = [{"backend": "gdrive", "client_id": "cid", "refresh_token": "rt-secreto-9"}]
    cf.save_persisted(guardado)
    r = _cli("estado")
    assert "espejo 1: gdrive" in r.stdout and "rt-secreto-9" not in r.stdout and "carpeta" in r.stdout
