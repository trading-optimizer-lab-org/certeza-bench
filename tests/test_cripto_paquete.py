"""Cifrado MEM2 con AAD (A2), validacion de claves (A3) y extraccion verificada con limites (A2)."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import tarfile

import secrets
import subprocess

import pytest

import nube
from conftest import crear_proyecto, nota
from nube import cripto, paquete
from nube.config import ConfigError, parse_key
from nube.config import gh_cli_token as GH_REAL  # antes de que conftest lo sustituya en cada prueba


def test_a3_validacion_de_claves():
    k = nube.generate_key_b64()
    assert parse_key(k)[0] == "raw"
    assert parse_key(os.urandom(32).hex())[0] == "raw"
    assert parse_key(base64.b64encode(os.urandom(32)).decode())[0] == "raw"
    assert parse_key("una frase de paso larga y variada 2026")[0] == "passphrase"
    for mala in ("", "abc", "corta123", "a" * 30):
        with pytest.raises(ConfigError):
            parse_key(mala)


def test_a2_aad_liga_proyecto_y_revision():
    k = nube.generate_key_b64()
    blob = cripto.encrypt_v2(b"datos", k, {"proj": "p1", "rev": "r1", "parents": []})
    hdr, data = cripto.decrypt_v2(blob, k, {"proj": "p1", "rev": "r1"})
    assert data == b"datos" and hdr["kdf"]["alg"] == "raw"
    with pytest.raises(cripto.IntegrityError):
        cripto.decrypt_v2(blob, k, {"proj": "p2", "rev": "r1"})
    with pytest.raises(cripto.IntegrityError):
        cripto.decrypt_v2(blob, nube.generate_key_b64(), {"proj": "p1"})
    alterado = bytearray(blob)
    alterado[12] ^= 1  # dentro de la cabecera JSON
    with pytest.raises(cripto.IntegrityError):
        cripto.decrypt_v2(bytes(alterado), k, {"proj": "p1"})


def test_a3_frase_de_paso_usa_scrypt_con_sal_por_paquete():
    frase = "esta frase de paso es larga y distinta 99"
    a = cripto.encrypt_v2(b"x", frase, {"proj": "p"})
    b = cripto.encrypt_v2(b"x", frase, {"proj": "p"})
    ha, hb = cripto.peek_header(a), cripto.peek_header(b)
    assert ha["kdf"]["alg"] == "scrypt" and ha["kdf"]["salt"] != hb["kdf"]["salt"]
    assert cripto.decrypt_v2(a, frase, {"proj": "p"})[1] == b"x"
    with pytest.raises(cripto.IntegrityError):
        cripto.decrypt_v2(a, nube.generate_key_b64(), {"proj": "p"})


def test_formato_antiguo_solo_lectura_con_derivacion_antigua():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    frase = "clave-manual-antigua"
    key = hashlib.sha256(frase.encode()).digest()
    nonce = os.urandom(12)
    blob = b"MEM1" + nonce + AESGCM(key).encrypt(nonce, b"viejo", b"MEM1")
    assert cripto.decrypt_legacy_v1(blob, frase) == b"viejo"


def test_pack_determinista_y_manifiesto_coherente(tmp_path):
    root = crear_proyecto(tmp_path)
    nota(root, "a.md", "Hola.", name="a")
    files, _ = paquete.read_local(root)
    assert paquete.pack(files) == paquete.pack(files)
    out, man = paquete.unpack_verified(paquete.pack(files))
    assert out == files and man == paquete.manifest_of(files)


def _tar(members: list[tuple[tarfile.TarInfo, bytes]]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tf:
        for info, data in members:
            tf.addfile(info, io.BytesIO(data) if data is not None else None)
    return raw.getvalue()


def _info(name: str, data: bytes = b"", kind=tarfile.REGTYPE) -> tarfile.TarInfo:
    i = tarfile.TarInfo(name)
    i.size = len(data) if kind == tarfile.REGTYPE else 0
    i.type = kind
    if kind == tarfile.SYMTYPE:
        i.linkname = "../../etc/passwd"
    return i


def _manifest(files: dict[str, bytes]) -> bytes:
    return json.dumps({n: {"sha256": hashlib.sha256(d).hexdigest(), "size": len(d)} for n, d in files.items()}).encode()


@pytest.mark.parametrize("caso", ["traversal", "absoluta", "enlace", "fuera_manifiesto", "hash", "ejecutable"])
def test_a2_extraccion_rechaza_paquetes_peligrosos(caso):
    buena = {"memoria/estado.md": b"ok"}
    if caso == "traversal":
        miembros = [(_info(paquete.MANIFEST_NAME, _manifest(buena)), _manifest(buena)), (_info("../x.md", b"x"), b"x")]
    elif caso == "absoluta":
        miembros = [(_info("/etc/x.md", b"x"), b"x")]
    elif caso == "enlace":
        miembros = [(_info("memoria/link.md", kind=tarfile.SYMTYPE), None)]
    elif caso == "fuera_manifiesto":
        miembros = [(_info(paquete.MANIFEST_NAME, _manifest(buena)), _manifest(buena)),
                    (_info("memoria/estado.md", b"ok"), b"ok"), (_info("memoria/extra.md", b"z"), b"z")]
    elif caso == "hash":
        mala = {"memoria/estado.md": b"otro"}
        miembros = [(_info(paquete.MANIFEST_NAME, _manifest(mala)), _manifest(mala)), (_info("memoria/estado.md", b"ok!!"), b"ok!!")]
    else:
        ej = {"memoria/mem.py": b"import os"}
        miembros = [(_info(paquete.MANIFEST_NAME, _manifest(ej)), _manifest(ej)), (_info("memoria/mem.py", b"import os"), b"import os")]
    with pytest.raises(paquete.PaqueteError):
        paquete.unpack_verified(_tar(miembros))


def test_a2_limites_anti_bomba(monkeypatch):
    files = {f"memoria/n{i}.md": b"x" * 100 for i in range(10)}
    blob = paquete.pack(files)
    monkeypatch.setattr(paquete, "MAX_MEMBERS", 5)
    with pytest.raises(paquete.PaqueteError, match="miembros"):
        paquete.unpack_verified(blob)
    monkeypatch.setattr(paquete, "MAX_MEMBERS", 100)
    monkeypatch.setattr(paquete, "MAX_TOTAL_BYTES", 500)
    with pytest.raises(paquete.PaqueteError, match="bytes"):
        paquete.unpack_verified(blob)


def test_a3_nube_json_privado_en_disco(entorno_aislado):
    p = nube.save_persisted({"backend": "github", "repo": "u/v", "key": nube.generate_key_b64()})
    assert p.exists() and p.parent == entorno_aislado / ".certeza"
    assert nube.describe_permissions(p) == "privado"
    with pytest.raises(ConfigError):
        nube.save_persisted({"backend": "github", "session_token": "x"})


def test_a3_tokens_de_entorno_no_se_guardan(entorno_aislado, monkeypatch):
    nube.save_persisted({"backend": "github", "repo": "u/v", "key": nube.generate_key_b64()})
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secreto_de_entorno")
    cfg = nube.effective_config()
    assert cfg["token"] == "ghp_secreto_de_entorno"
    assert "ghp_secreto_de_entorno" not in nube.config_file().read_text(encoding="utf-8")
    assert "token" not in nube.load_persisted()


def test_token_nunca_se_guarda_en_nube_json(entorno_aislado):
    with pytest.raises(ConfigError, match="olvidar-token"):
        nube.save_persisted({"backend": "github", "repo": "u/v", "token": "ghp_x", "key": nube.generate_key_b64()})
    assert not nube.config_file().exists()


def test_gh_auth_token_solo_una_vez_y_solo_si_hace_falta(entorno_aislado, monkeypatch):
    import nube.config as cf

    llamadas = []
    real_run = subprocess.run

    def falso_run(args, **kw):
        if list(args[:1]) != ["gh"]:
            return real_run(args, **kw)  # icacls y similares
        llamadas.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="tok-gh\n", stderr="")

    exe_real = cf.exe_sin_cwd
    monkeypatch.setattr(cf, "exe_sin_cwd", lambda n: "gh" if n == "gh" else exe_real(n))  # sin depender de gh instalado
    monkeypatch.setattr(cf, "gh_cli_token", GH_REAL)
    monkeypatch.setattr(cf, "_GH_TOKEN", None)
    monkeypatch.setattr(cf.subprocess, "run", falso_run)
    nube.save_persisted({"backend": "github", "repo": "u/v", "key": nube.generate_key_b64()})
    assert nube.effective_config()["token"] == "tok-gh"
    assert nube.effective_config()["token"] == "tok-gh"
    assert len(llamadas) == 1, "una sola llamada a gh por proceso"
    monkeypatch.setattr(cf, "_GH_TOKEN", None)
    monkeypatch.setenv("GITHUB_TOKEN", "de-entorno")
    assert nube.effective_config()["token"] == "de-entorno"
    monkeypatch.delenv("GITHUB_TOKEN")
    nube.save_persisted({"backend": "s3", "endpoint": "https://e.test", "bucket": "b", "key": nube.generate_key_b64()})
    nube.effective_config()
    assert len(llamadas) == 1, "con token de entorno o con S3 no se llama a gh"


def test_scrypt_se_deriva_una_vez_por_sal(monkeypatch):
    frase = f"frase de prueba larga y unica {secrets.token_hex(4)}"
    real = hashlib.scrypt
    llamadas = []

    def contando(*a, **k):
        llamadas.append(1)
        return real(*a, **k)

    monkeypatch.setattr(cripto.hashlib, "scrypt", contando)
    blob = cripto.encrypt_v2(b"x", frase, {"proj": "p"})
    for _ in range(3):
        assert cripto.decrypt_v2(blob, frase, {"proj": "p"})[1] == b"x"
    assert len(llamadas) == 1
    cripto.encrypt_v2(b"y", frase, {"proj": "p"})
    assert len(llamadas) == 2, "cada paquete nuevo lleva su propia sal"


def test_clave_equivocada_y_manipulacion_son_clave_incorrecta():
    k = nube.generate_key_b64()
    blob = cripto.encrypt_v2(b"datos", k, {"proj": "p", "rev": "r"})
    with pytest.raises(cripto.ClaveIncorrecta):
        cripto.decrypt_v2(blob, nube.generate_key_b64(), {"proj": "p"})
    with pytest.raises(cripto.ClaveIncorrecta):
        cripto.decrypt_v2(blob[:-1] + bytes([blob[-1] ^ 1]), k, {"proj": "p"})
    with pytest.raises(cripto.IntegrityError) as exc:
        cripto.decrypt_v2(blob, k, {"proj": "otro"})
    assert not isinstance(exc.value, cripto.ClaveIncorrecta), "un paquete ajeno no es problema de clave"


def test_paquete_rechaza_rutas_que_solo_difieren_en_mayusculas():
    blob = paquete.pack({"memoria/notas/a.md": b"1", "memoria/notas/A.md": b"2"})
    with pytest.raises(paquete.PaqueteError, match="mayusculas"):
        paquete.unpack_verified(blob)
