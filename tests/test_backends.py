"""Pruebas de nube/backends.py con httpx.MockTransport: sin red, sin ~/.certeza y sin proyectos reales."""
import base64
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from nube.backends import (AlreadyExists, BackendError, GitHubBackend, NotFound, OfflineError, RemoteObj, S3Backend,
                           aviso_r2)

API, UP, DL = "api.test", "up.test", "dl.test"
RUTA_TAG = "/repos/u/vault/releases/tags/certeza-proy-abc"
RUTA_RELEASES = "/repos/u/vault/releases"
RUTA_ASSETS = "/repos/u/vault/releases/1/assets"
RUTA_COMMITS = "/repos/u/vault/commits"
RUTA_README = "/repos/u/vault/contents/README.md"
RUTA_REPO = "/repos/u/vault"
RELEASE = {"id": 1, "tag_name": "certeza-proy-abc",
           "upload_url": "https://up.test/repos/u/vault/releases/1/assets{?name,label}"}
HASH_VACIO = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
FECHA = datetime(2013, 5, 24, tzinfo=timezone.utc)


def fabrica(status, body=None):
    return lambda: httpx.Response(status, json=body)


def secuencia(*fabricas):
    """Devuelve las respuestas en orden; la ultima se repite."""
    cola = list(fabricas)

    def siguiente():
        return (cola.pop(0) if len(cola) > 1 else cola[0])()

    return siguiente


class Servidor:
    """Mock de GitHub: una entrada por (metodo, host, ruta). Una peticion sin entrada hace fallar la prueba."""

    def __init__(self, rutas):
        self.rutas = rutas
        self.peticiones = []

    def __call__(self, request):
        self.peticiones.append(request)
        clave = (request.method, request.url.host, request.url.path)
        if clave not in self.rutas:
            raise AssertionError(f"Peticion sin mock: {clave}")
        return self.rutas[clave]()


def gh(transport):
    return GitHubBackend("u/vault", "t", "https://api.test", "https://up.test",
                         transport=httpx.MockTransport(transport))


def sin_peticiones(request):
    raise AssertionError(f"No debia salir ninguna peticion: {request.url}")


def s3(handler, **kw):
    return S3Backend(endpoint="https://acc.r2.test/prefijo", bucket="b", access_key="AK", secret_key="SK",
                     transport=httpx.MockTransport(handler), **kw)


PAGINA_1 = """<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<IsTruncated>true</IsTruncated>
<NextContinuationToken>abc</NextContinuationToken>
<Contents><Key>proyectos/x/revs/r-1.mem.enc</Key><Size>10</Size></Contents>
<Contents><Key>proyectos/x/revs/r-2.mem.enc</Key><Size>20</Size></Contents>
</ListBucketResult>"""

PAGINA_2 = """<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<IsTruncated>false</IsTruncated>
<Contents><Key>proyectos/x/revs/r-3.mem.enc</Key><Size>30</Size></Contents>
</ListBucketResult>"""

LISTADO_MAPEO = """<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<IsTruncated>false</IsTruncated>
<Contents><Key>proyectos/x/revs/r-1.mem.enc</Key><Size>10</Size></Contents>
<Contents><Key>proyectos/x/latest.mem.enc</Key><Size>11</Size></Contents>
<Contents><Key>proyectos/x/snapshots/20261208-083844.mem.enc</Key><Size>12</Size></Contents>
</ListBucketResult>"""


# ============================================================ GitHub
def test_gh_listar_sin_release_devuelve_vacio_y_no_crea_nada():
    srv = Servidor({("GET", API, RUTA_TAG): fabrica(404)})
    assert gh(srv).list_project("abc") == []
    assert [r.method for r in srv.peticiones] == ["GET"]


def test_gh_get_de_release_inexistente_lanza_notfound_sin_post():
    srv = Servidor({("GET", API, RUTA_TAG): fabrica(404)})
    with pytest.raises(NotFound):
        gh(srv).get("abc", "r-1.mem.enc")
    assert not [r for r in srv.peticiones if r.method == "POST"]


def test_gh_put_new_crea_la_release_y_sube_al_upload_url_con_nombre():
    data = b"0123456789"
    srv = Servidor({
        ("GET", API, RUTA_TAG): fabrica(404),
        ("POST", API, RUTA_RELEASES): fabrica(201, RELEASE),
        ("GET", API, RUTA_ASSETS): fabrica(200, []),
        ("POST", UP, RUTA_ASSETS): fabrica(201, {"id": 9, "name": "r-1.mem.enc", "size": len(data)}),
    })
    gh(srv).put_new("abc", "r-1.mem.enc", data)
    crear = next(r for r in srv.peticiones if r.method == "POST" and r.url.path == RUTA_RELEASES)
    assert json.loads(crear.content)["tag_name"] == "certeza-proy-abc"
    subida = next(r for r in srv.peticiones if r.method == "POST" and r.url.host == UP)
    assert subida.url.path == RUTA_ASSETS
    assert subida.url.params["name"] == "r-1.mem.enc"
    assert subida.content == data


def test_gh_put_new_con_asset_existente_lanza_alreadyexists_sin_borrar_ni_subir():
    srv = Servidor({
        ("GET", API, RUTA_TAG): fabrica(200, RELEASE),
        ("GET", API, RUTA_ASSETS): fabrica(200, [{"id": 5, "name": "r-1.mem.enc", "size": 3}]),
    })
    with pytest.raises(AlreadyExists):
        gh(srv).put_new("abc", "r-1.mem.enc", b"abc")
    assert not [r for r in srv.peticiones if r.method in ("DELETE", "POST")]


def test_gh_422_seguido_de_get_200_usa_la_release_de_otro_cliente_sin_readme():
    srv = Servidor({
        ("GET", API, RUTA_TAG): secuencia(fabrica(404), fabrica(200, RELEASE)),
        ("POST", API, RUTA_RELEASES): fabrica(422, {"message": "Validation Failed"}),
        ("GET", API, RUTA_ASSETS): fabrica(200, []),
        ("POST", UP, RUTA_ASSETS): fabrica(201, {"id": 9, "size": 3}),
    })
    gh(srv).put_new("abc", "r-1.mem.enc", b"abc")
    assert not [r for r in srv.peticiones if r.url.path in (RUTA_README, RUTA_COMMITS)]
    assert [r for r in srv.peticiones if r.url.host == UP]


def test_gh_422_con_repo_vacio_crea_readme_y_reintenta_la_release():
    srv = Servidor({
        ("GET", API, RUTA_TAG): fabrica(404),
        ("POST", API, RUTA_RELEASES): secuencia(fabrica(422, {"message": "Validation Failed"}), fabrica(201, RELEASE)),
        ("GET", API, RUTA_COMMITS): fabrica(409, {"message": "Git Repository is empty."}),
        ("PUT", API, RUTA_README): fabrica(201, {"content": {}}),
        ("GET", API, RUTA_ASSETS): fabrica(200, []),
        ("POST", UP, RUTA_ASSETS): fabrica(201, {"id": 9, "size": 3}),
    })
    gh(srv).put_new("abc", "r-1.mem.enc", b"abc")
    posts = [i for i, r in enumerate(srv.peticiones) if r.method == "POST" and r.url.path == RUTA_RELEASES]
    put = next(i for i, r in enumerate(srv.peticiones) if r.method == "PUT")
    assert len(posts) == 2
    assert posts[0] < put < posts[1]
    readme = srv.peticiones[put]
    assert readme.url.path == RUTA_README
    assert base64.b64decode(json.loads(readme.content)["content"]).startswith(b"# certeza-vault")


def test_gh_list_project_pagina_los_assets_y_suma_103():
    paginas = []

    def servidor(request):
        if request.url.path == RUTA_TAG:
            return httpx.Response(200, json=RELEASE)
        pagina = int(request.url.params["page"])
        paginas.append((pagina, request.url.params["per_page"]))
        n = 100 if pagina == 1 else 3
        return httpx.Response(200, json=[{"name": f"p{pagina}-{i}.mem.enc", "size": 1} for i in range(n)])

    assert len(gh(servidor).list_project("abc")) == 103
    assert paginas == [(1, "100"), (2, "100")]


def test_gh_get_sigue_302_y_no_envia_authorization_al_otro_host():
    srv = Servidor({
        ("GET", API, RUTA_TAG): fabrica(200, RELEASE),
        ("GET", API, RUTA_ASSETS): fabrica(200, [{"id": 77, "name": "r-1.mem.enc", "size": 5}]),
        ("GET", API, "/repos/u/vault/releases/assets/77"):
            lambda: httpx.Response(302, headers={"location": "https://dl.test/archivo"}),
        ("GET", DL, "/archivo"): lambda: httpx.Response(200, content=b"hello"),
    })
    assert gh(srv).get("abc", "r-1.mem.enc") == b"hello"
    principal = next(r for r in srv.peticiones if r.url.host == API and r.url.path.endswith("/77"))
    assert principal.headers["authorization"] == "Bearer t"
    desvio = next(r for r in srv.peticiones if r.url.host == DL)
    assert "authorization" not in desvio.headers


@pytest.mark.parametrize("status, cuerpo, esperado", [
    (200, {"private": True, "visibility": "private"}, "privado"),
    (200, {"private": False, "visibility": "public"}, "publico"),
    (404, {"message": "Not Found"}, "desconocido"),
])
def test_gh_visibility(status, cuerpo, esperado):
    srv = Servidor({("GET", API, RUTA_REPO): fabrica(status, cuerpo)})
    assert gh(srv).visibility() == esperado


def test_gh_sin_conexion_lanza_offline():
    def sin_red(request):
        raise httpx.ConnectError("sin red", request=request)

    with pytest.raises(OfflineError):
        gh(sin_red).list_project("abc")


# ============================================================ S3 / R2
def test_s3_canonical_path_firma_con_el_prefijo_del_endpoint():
    assert s3(sin_peticiones).canonical_path("proyectos/x/revs/r-1.mem.enc").startswith("/prefijo/b/")


def test_s3_sign_coincide_con_el_vector_de_aws_get_con_rango():
    b = S3Backend(endpoint="https://examplebucket.s3.amazonaws.com", bucket="x",
                  access_key="AKIAIOSFODNN7EXAMPLE", secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                  region="us-east-1", transport=httpx.MockTransport(sin_peticiones), now=lambda: FECHA)
    auth = b.sign("GET", "/test.txt", [], HASH_VACIO, {"range": "bytes=0-9"})["authorization"]
    assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, ")
    assert "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, " in auth
    assert auth.endswith("Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")


def test_s3_session_token_va_en_cabecera_y_en_signedheaders():
    b = s3(sin_peticiones, session_token="tok", now=lambda: FECHA)
    cabeceras = b.sign("GET", "/b", [], HASH_VACIO, {})
    assert cabeceras["x-amz-security-token"] == "tok"
    assert "SignedHeaders=host;x-amz-content-sha256;x-amz-date;x-amz-security-token, " in cabeceras["authorization"]


def test_s3_list_prefix_sigue_la_paginacion_y_suma_las_dos_paginas():
    peticiones = []

    def servidor(request):
        peticiones.append(request)
        if request.url.params.get("continuation-token") == "abc":
            return httpx.Response(200, text=PAGINA_2)
        return httpx.Response(200, text=PAGINA_1)

    claves = s3(servidor).list_prefix("proyectos/x/")
    assert len(claves) == 3
    assert "continuation-token" not in peticiones[0].url.params
    assert peticiones[1].url.params["continuation-token"] == "abc"


def test_s3_put_new_envia_if_none_match_y_412_es_alreadyexists():
    peticiones = []

    def servidor(request):
        peticiones.append(request)
        return httpx.Response(412, text="<Error><Code>PreconditionFailed</Code></Error>")

    with pytest.raises(AlreadyExists):
        s3(servidor, now=lambda: FECHA).put_new("x", "r-1.mem.enc", b"abc")
    assert len(peticiones) == 1
    assert peticiones[0].method == "PUT"
    assert peticiones[0].headers["if-none-match"] == "*"


@pytest.mark.parametrize("status, esperado", [(200, "publico"), (403, "privado")])
def test_s3_visibility_anonimo(status, esperado):
    peticiones = []

    def servidor(request):
        peticiones.append(request)
        return httpx.Response(status, text="<Error/>")

    assert s3(servidor).visibility() == esperado
    assert "authorization" not in peticiones[0].headers


def test_s3_list_project_mapea_claves_a_nombres():
    b = s3(lambda request: httpx.Response(200, text=LISTADO_MAPEO))
    assert b.list_project("x") == [
        RemoteObj("latest.mem.enc", 11),
        RemoteObj("r-1.mem.enc", 10),
        RemoteObj("snap-20261208-083844.mem.enc", 12),
    ]


@pytest.mark.parametrize("head, esperado", [(200, "existe"), (404, "sube"), (500, "error")])
def test_s3_sin_escritura_condicional_comprueba_con_head(head, esperado):
    peticiones = []

    def servidor(request):
        peticiones.append(request)
        if request.method == "PUT" and "if-none-match" in request.headers:
            return httpx.Response(501, text="<Error><Code>NotImplemented</Code></Error>")
        if request.method == "HEAD":
            return httpx.Response(head)
        return httpx.Response(200)

    b = s3(servidor, now=lambda: FECHA)
    if esperado == "existe":
        with pytest.raises(AlreadyExists):
            b.put_new("x", "r-1.mem.enc", b"abc")
        assert [r.method for r in peticiones] == ["PUT", "HEAD"]
    elif esperado == "error":
        with pytest.raises(BackendError):
            b.put_new("x", "r-1.mem.enc", b"abc")
        assert [r.method for r in peticiones] == ["PUT", "HEAD"], "sin confirmar que no existe, no se sube"
    else:
        b.put_new("x", "r-1.mem.enc", b"abc")
        assert [r.method for r in peticiones] == ["PUT", "HEAD", "PUT"]
        assert "if-none-match" not in peticiones[2].headers and peticiones[2].content == b"abc"


def test_aviso_r2_solo_en_endpoints_de_cloudflare():
    assert "r2.dev" in aviso_r2("https://abc123.r2.cloudflarestorage.com")
    assert aviso_r2("https://s3.eu-west-1.amazonaws.com") == "" and aviso_r2("") == ""


# ============================================================ GitHub: errores del servidor y borrado
@pytest.mark.parametrize("status", [500, 502, 429])
def test_gh_errores_del_servidor_no_se_confunden_con_proyecto_vacio(status):
    srv = Servidor({("GET", API, RUTA_TAG): fabrica(status, {"message": "x"})})
    with pytest.raises(BackendError) as exc:
        gh(srv).list_project("abc")
    assert not isinstance(exc.value, (NotFound, OfflineError))
    srv = Servidor({("GET", API, RUTA_TAG): fabrica(status, {"message": "x"})})
    with pytest.raises(BackendError):
        gh(srv).put_new("abc", "r-1.mem.enc", b"abc")
    assert not [r for r in srv.peticiones if r.method == "POST"], "un 5xx/429 nunca crea la release"


@pytest.mark.parametrize("ruta, metodo", [(("GET", API, RUTA_ASSETS), "list"), (("POST", UP, RUTA_ASSETS), "put")])
def test_gh_5xx_al_listar_assets_o_subir_es_error(ruta, metodo):
    rutas = {("GET", API, RUTA_TAG): fabrica(200, RELEASE), ("GET", API, RUTA_ASSETS): fabrica(200, [])}
    rutas[ruta] = fabrica(503, {"message": "x"})
    b = gh(Servidor(rutas))
    with pytest.raises(BackendError):
        b.list_project("abc") if metodo == "list" else b.put_new("abc", "r-1.mem.enc", b"abc")


@pytest.mark.parametrize("status, falla", [(204, False), (404, False), (500, True)])
def test_gh_delete_borra_el_asset_por_id(status, falla):
    srv = Servidor({
        ("GET", API, RUTA_TAG): fabrica(200, RELEASE),
        ("GET", API, RUTA_ASSETS): fabrica(200, [{"id": 5, "name": "r-1.mem.enc", "size": 3}]),
        ("DELETE", API, "/repos/u/vault/releases/assets/5"): fabrica(status),
    })
    if falla:
        with pytest.raises(BackendError):
            gh(srv).delete("abc", "r-1.mem.enc")
    else:
        gh(srv).delete("abc", "r-1.mem.enc")
    assert [r.method for r in srv.peticiones].count("DELETE") == 1


def test_gh_delete_de_un_asset_que_no_existe_no_borra_nada():
    srv = Servidor({
        ("GET", API, RUTA_TAG): fabrica(200, RELEASE),
        ("GET", API, RUTA_ASSETS): fabrica(200, [{"id": 5, "name": "r-1.mem.enc", "size": 3}]),
    })
    gh(srv).delete("abc", "r-9.mem.enc")
    assert "DELETE" not in [r.method for r in srv.peticiones]


def test_gh_asset_de_subida_cortada_no_es_revision_ni_se_descarga():
    """Un 502 al subir deja un asset vacio en estado `starter`: no puede contar como cabeza."""
    srv = Servidor({
        ("GET", API, RUTA_TAG): fabrica(200, RELEASE),
        ("GET", API, RUTA_ASSETS): fabrica(200, [
            {"id": 1, "name": "r-cortada.mem.enc", "size": 0, "state": "starter"},
            {"id": 2, "name": "r-buena.mem.enc", "size": 5, "state": "uploaded"}]),
    })
    assert gh(srv).list_project("abc") == [RemoteObj("r-buena.mem.enc", 5)]
    with pytest.raises(NotFound):
        gh(srv).get("abc", "r-cortada.mem.enc")


def test_gh_al_subir_borra_subidas_cortadas_viejas_y_respeta_las_recientes():
    ahora = datetime.now(timezone.utc)
    vieja = (ahora - timedelta(hours=3)).isoformat().replace("+00:00", "Z")
    reciente = (ahora - timedelta(minutes=2)).isoformat().replace("+00:00", "Z")
    data = b"abc"
    srv = Servidor({
        ("GET", API, RUTA_TAG): fabrica(200, RELEASE),
        ("GET", API, RUTA_ASSETS): fabrica(200, [
            {"id": 7, "name": "r-vieja.mem.enc", "size": 0, "state": "starter", "created_at": vieja},
            {"id": 8, "name": "r-en-curso.mem.enc", "size": 0, "state": "starter", "created_at": reciente},
            {"id": 9, "name": "r-buena.mem.enc", "size": 5, "state": "uploaded", "created_at": vieja}]),
        ("DELETE", API, "/repos/u/vault/releases/assets/7"): fabrica(204),
        ("POST", UP, RUTA_ASSETS): fabrica(201, {"id": 10, "name": "r-nueva.mem.enc", "size": len(data)}),
    })
    gh(srv).put_new("abc", "r-nueva.mem.enc", data)
    borradas = [r.url.path for r in srv.peticiones if r.method == "DELETE"]
    assert borradas == ["/repos/u/vault/releases/assets/7"]


def test_cache_de_visibilidad_no_se_alarga_con_un_reloj_atrasado_ni_rompe_con_basura(tmp_path, monkeypatch):
    from nube import config as cf

    monkeypatch.setattr(cf, "config_dir", lambda: tmp_path)
    cf.store_visibility("v1", "privado", 10_000.0)
    assert cf.cached_visibility("v1", 10_100.0) == "privado"
    assert cf.cached_visibility("v1", 9_000.0) is None, "sello en el futuro: se comprueba de nuevo"
    (tmp_path / "boveda-visibilidad.json").write_text("[1, 2]", encoding="utf-8")
    assert cf.cached_visibility("v1", 10_100.0) is None
    cf.store_visibility("v1", "privado", 10_000.0)
    assert cf.cached_visibility("v1", 10_100.0) == "privado"
