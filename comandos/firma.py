"""`certeza firma`: firma SSH de decisiones con `ssh-keygen -Y sign` y comprobacion con `ssh-keygen -Y verify`.

Cada firma es una linea de memoria/firmas.jsonl (`merge=union`): la decision, el SHA-256 canonico de su registro,
quien firma, la fecha, la clave publica, su huella y la firma SSH del espacio de nombres `certeza-decision`.
El mensaje firmado lleva el id, el SHA-256, el firmante y la fecha, asi que cambiar un solo byte de la decision o
de cualquier campo de la firma hace fallar la comprobacion. ssh-keygen se llama siempre sin shell.
Si no hay ssh-keygen, o no admite -Y (OpenSSH < 8.1), avisa y sale con 3 sin tocar nada mas.
`verificar` solo sale con 0 si las firmas son integras y estan autorizadas por la lista de --firmantes; integras
pero sin esa lista sale con 4.
"""
from __future__ import annotations

import base64
import binascii
import datetime as _dt
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from comandos import i18n, raiz

NAMESPACE = "certeza-decision"
SIN_AUTORIZAR = 4  # `verificar` sin --firmantes: firmas integras pero no autorizadas, codigo de salida distinto de 0
FIRMAS = "firmas.jsonl"
VERSION = 1
# Campos que pone el sistema o que cambian sin cambiar lo decidido: no entran en la huella canonica.
EXCLUIDOS = ("superseded_by", "reutilizada", "indice_pendiente", "confianza", "confirmacion")
CABECERA, PIE = "-----BEGIN SSH SIGNATURE-----", "-----END SSH SIGNATURE-----"
FIRMANTE_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
FALLOS = ("alterada", "firma_invalida", "corrupta", "decision_no_existe", "sin_firma")

MENSAJES_FIRMA = {
    "es": {
        "firma.ayuda": "Firma SSH de decisiones: firmar una o verificar las firmas (ssh-keygen -Y)",
        "firma.sin_memoria": "[ERROR] {carpeta} no tiene memoria/. Montala con: certeza montar \"{carpeta}\"",
        "firma.sin_ssh_keygen": "[AVISO] No se encuentra ssh-keygen: no se puede firmar ni comprobar firmas. "
                                "Instala OpenSSH 8.1 o posterior. La memoria sigue funcionando igual.",
        "firma.sin_soporte": "[AVISO] Este ssh-keygen no admite -Y (hace falta OpenSSH 8.1 o posterior). "
                             "La memoria sigue funcionando igual.",
        "firma.falta_id": "[ERROR] Indica la decision: certeza firma firmar <dec-id> --clave <ruta-clave-ssh>",
        "firma.falta_clave": "[ERROR] Indica la clave SSH con --clave <ruta> (no existe: {clave}).",
        "firma.falta_firmantes": "[ERROR] No existe el archivo de firmantes {ruta}.",
        "firma.no_existe": "[ERROR] No existe la decision {id} (o el id es ambiguo).",
        "firma.firmante_invalido": "[ERROR] Firmante no valido: {firmante} (solo letras, cifras y . _ @ + -).",
        "firma.fallo": "[ERROR] ssh-keygen no ha podido firmar: {detalle}",
        "firma.firmada": "[OK] Decision {id} firmada por {firmante} ({huella}). Firma en memoria/firmas.jsonl.",
        "firma.valida": "[OK] {id}: firma valida de {firmante} ({huella}).",
        "firma.valida_lista": "[OK] {id}: firma valida de {firmante} ({huella}), que esta en la lista de confianza.",
        "firma.sin_lista": "Integridad comprobada con la clave guardada en la firma. Para contrastar quien firma, "
                           "usa --firmantes <archivo allowed_signers>.",
        "firma.alterada": "[FALLO] {id}: la decision ha cambiado desde que se firmo (su huella no coincide).",
        "firma.firma_invalida": "[FALLO] {id}: la firma no es valida o se ha alterado.",
        "firma.corrupta": "[FALLO] Linea {linea} de memoria/firmas.jsonl ilegible o alterada.",
        "firma.decision_no_existe": "[FALLO] {id}: la decision firmada ya no existe.",
        "firma.no_comprobada": "[AVISO] {id}: firma sin comprobar (falta ssh-keygen con -Y); la huella de la "
                               "decision coincide.",
        "firma.sin_firma": "[FALLO] {id}: no tiene ninguna firma.",
        "firma.ninguna": "No hay firmas en memoria/firmas.jsonl.",
        "firma.resumen": "{validas} de {total} firmas validas.",
    },
    "en": {
        "firma.ayuda": "SSH signatures for decisions: sign one or verify the signatures (ssh-keygen -Y)",
        "firma.sin_memoria": "[ERROR] {carpeta} has no memoria/. Set it up with: certeza init \"{carpeta}\"",
        "firma.sin_ssh_keygen": "[WARNING] ssh-keygen not found: signatures cannot be made or checked. "
                                "Install OpenSSH 8.1 or later. Memory keeps working as usual.",
        "firma.sin_soporte": "[WARNING] This ssh-keygen does not support -Y (OpenSSH 8.1 or later is needed). "
                             "Memory keeps working as usual.",
        "firma.falta_id": "[ERROR] Give the decision: certeza firma firmar <dec-id> --clave <ssh-key-path>",
        "firma.falta_clave": "[ERROR] Give the SSH key with --clave <path> (not found: {clave}).",
        "firma.falta_firmantes": "[ERROR] The signers file {ruta} does not exist.",
        "firma.no_existe": "[ERROR] Decision {id} does not exist (or the id is ambiguous).",
        "firma.firmante_invalido": "[ERROR] Invalid signer: {firmante} (only letters, digits and . _ @ + -).",
        "firma.fallo": "[ERROR] ssh-keygen could not sign: {detalle}",
        "firma.firmada": "[OK] Decision {id} signed by {firmante} ({huella}). Signature in memoria/firmas.jsonl.",
        "firma.valida": "[OK] {id}: valid signature by {firmante} ({huella}).",
        "firma.valida_lista": "[OK] {id}: valid signature by {firmante} ({huella}), who is in the trusted list.",
        "firma.sin_lista": "Integrity checked with the key stored in the signature. To check who signed, "
                           "use --firmantes <allowed_signers file>.",
        "firma.alterada": "[FAIL] {id}: the decision changed after it was signed (its fingerprint differs).",
        "firma.firma_invalida": "[FAIL] {id}: the signature is not valid or was altered.",
        "firma.corrupta": "[FAIL] Line {linea} of memoria/firmas.jsonl is unreadable or altered.",
        "firma.decision_no_existe": "[FAIL] {id}: the signed decision no longer exists.",
        "firma.no_comprobada": "[WARNING] {id}: signature not checked (no ssh-keygen with -Y); the decision "
                               "fingerprint matches.",
        "firma.sin_firma": "[FAIL] {id}: it has no signature.",
        "firma.ninguna": "There are no signatures in memoria/firmas.jsonl.",
        "firma.resumen": "{validas} of {total} signatures valid.",
    },
}
for _lang, _msgs in MENSAJES_FIRMA.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)
t = i18n.t


def registrar(sub) -> None:
    p = sub.add_parser("firma", help=t("firma.ayuda"))
    p.add_argument("accion", choices=["firmar", "verificar"])
    p.add_argument("id", nargs="?", default=None, help="Decision (dec-...) a firmar o verificar")
    p.add_argument("--clave", default="", help="Clave SSH privada para firmar (o la publica si esta en ssh-agent)")
    p.add_argument("--firmante", default="", help="Quien firma (por defecto, user.email de Git)")
    p.add_argument("--todas", action="store_true", help="Verifica todas las firmas de memoria/firmas.jsonl")
    p.add_argument("--firmantes", default="", help="Archivo allowed_signers con los firmantes de confianza")
    p.add_argument("--carpeta", default=".", help="Proyecto con memoria/ (por defecto, la carpeta actual)")
    p.add_argument("--json", action="store_true")


def ejecutar(args) -> None:
    m = raiz().motor()
    root = m.find_project_root(Path(args.carpeta).resolve())
    if not (root / "memoria").is_dir():
        res = {"codigo": 4, "lineas": [t("firma.sin_memoria", carpeta=root)]}
    elif args.accion == "firmar":
        res = firmar(m, root, args.id, args.clave, args.firmante)
    else:
        res = verificar(m, root, None if args.todas else args.id, args.firmantes)
    if args.json:
        print(json.dumps({k: v for k, v in res.items() if k != "lineas"} | {"mensajes": res.get("lineas", [])},
                         ensure_ascii=False, indent=1))
    else:
        for linea in res.get("lineas", []):
            print(linea)
    sys.exit(res["codigo"])


# ---------------------------------------------------------------- piezas
def ssh_keygen() -> str | None:
    """Ruta absoluta de ssh-keygen, nunca de la carpeta actual (M5: un repo ajeno podria traer ssh-keygen.exe)."""
    return raiz().buscar_ejecutable("ssh-keygen")


def _ejecutar(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    kw.setdefault("env", raiz().entorno_sin_carpeta_actual())
    return subprocess.run(cmd, shell=False, capture_output=True, timeout=kw.pop("timeout", 120), **kw)


def _sin_soporte(stderr: bytes) -> bool:
    texto = stderr.decode("utf-8", "replace").lower()
    return any(x in texto for x in ("unknown option", "illegal option", "invalid option"))


def huella_decision(rec: dict) -> str:
    """SHA-256 del registro en JSON canonico (claves ordenadas, sin espacios, UTF-8), sin los campos del sistema."""
    limpio = {k: v for k, v in rec.items() if k not in EXCLUIDOS}
    canon = json.dumps(limpio, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def mensaje(dec_id: str, sha: str, firmante: str, fecha: str) -> bytes:
    return f"{NAMESPACE} v{VERSION}\nid={dec_id}\nsha256={sha}\nfirmante={firmante}\nfecha={fecha}\n".encode("utf-8")


def _cadena(blob: bytes, i: int) -> tuple[bytes, int]:
    if i + 4 > len(blob):
        raise ValueError("corta")
    n = int.from_bytes(blob[i:i + 4], "big")
    if i + 4 + n > len(blob):
        raise ValueError("corta")
    return blob[i + 4:i + 4 + n], i + 4 + n


def leer_firma_ssh(armada: str) -> dict | None:
    """Clave publica y espacio de nombres de una firma SSHSIG armada. None si no esta en su forma exacta:
    cualquier byte de mas, de menos o cambiado en la armadura o en el base64 la invalida."""
    lineas = armada.split("\n")
    if len(lineas) < 3 or lineas[0] != CABECERA or lineas[-1] != PIE:
        return None
    cuerpo = lineas[1:-1]
    try:
        blob = base64.b64decode("".join(cuerpo), validate=True)
    except (binascii.Error, ValueError):
        return None
    ancho = len(cuerpo[0])
    rehecho = base64.b64encode(blob).decode("ascii")
    if ancho == 0 or [rehecho[i:i + ancho] for i in range(0, len(rehecho), ancho)] != cuerpo:
        return None
    try:
        if blob[:6] != b"SSHSIG" or int.from_bytes(blob[6:10], "big") != 1:
            return None
        pub, i = _cadena(blob, 10)
        ns, i = _cadena(blob, i)
        _, i = _cadena(blob, i)  # reservado
        _, i = _cadena(blob, i)  # algoritmo de hash
        _, i = _cadena(blob, i)  # firma
        tipo, _ = _cadena(pub, 0)
    except ValueError:
        return None
    if i != len(blob):
        return None
    return {"clave": f"{tipo.decode('ascii', 'replace')} {base64.b64encode(pub).decode('ascii')}",
            "huella": "SHA256:" + base64.b64encode(hashlib.sha256(pub).digest()).decode("ascii").rstrip("="),
            "namespace": ns.decode("utf-8", "replace")}


def _decisiones(m, root: Path) -> dict[str, dict]:
    """Ultima linea de cada decision tal como esta en decisiones.jsonl (sin resolver sustituciones)."""
    por_id: dict[str, dict] = {}
    for rec in m.read_decisions_raw(root)[0]:
        por_id[rec["id"]] = rec
    return por_id


def _resolver(ids, ref: str) -> str | None:
    ids = list(ids)
    if ref in ids:
        return ref
    pref = [i for i in ids if i.startswith(ref)] if len(ref) >= 6 else []
    return pref[0] if len(pref) == 1 else None


def _firmante_git(root: Path) -> str:
    git = raiz().buscar_ejecutable("git")
    if git is None:
        return ""
    try:
        r = _ejecutar([git, "-C", str(root), "config", "user.email"], timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    valor = r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else ""
    return valor if FIRMANTE_RE.match(valor) else ""


def _leer_firmas(root: Path) -> list[tuple[int, dict | None]]:
    ruta = root / "memoria" / FIRMAS
    if not ruta.exists():
        return []
    out = []
    for n, linea in enumerate(ruta.read_text(encoding="utf-8-sig", errors="replace").split("\n"), 1):
        if not linea.strip():
            continue
        try:
            rec = json.loads(linea)
        except ValueError:
            rec = None
        out.append((n, rec if isinstance(rec, dict) else None))
    return out


# ---------------------------------------------------------------- firmar
def firmar(m, root: Path, ref: str | None, clave: str, firmante: str = "") -> dict:
    if not ref:
        return {"codigo": 2, "lineas": [t("firma.falta_id")]}
    exe = ssh_keygen()
    if not exe:
        return {"codigo": 3, "disponible": False, "lineas": [t("firma.sin_ssh_keygen")]}
    decisiones = _decisiones(m, root)
    dec_id = _resolver(decisiones, ref)
    if not dec_id:
        return {"codigo": 1, "lineas": [t("firma.no_existe", id=ref)]}
    if not clave or not Path(clave).expanduser().is_file():
        return {"codigo": 2, "lineas": [t("firma.falta_clave", clave=clave or "-")]}
    firmante = firmante or _firmante_git(root) or "certeza"
    if not FIRMANTE_RE.match(firmante):
        return {"codigo": 2, "lineas": [t("firma.firmante_invalido", firmante=firmante)]}
    fecha = _dt.date.today().isoformat()
    sha = huella_decision(decisiones[dec_id])
    with tempfile.TemporaryDirectory(prefix="certeza-firma-") as tmp:
        msg = Path(tmp) / "mensaje"
        msg.write_bytes(mensaje(dec_id, sha, firmante, fecha))
        try:
            # stdin libre: si la clave tiene frase, ssh-keygen la pide en la consola.
            r = _ejecutar([exe, "-Y", "sign", "-f", str(Path(clave).expanduser()), "-n", NAMESPACE, str(msg)],
                          timeout=300, stdin=None)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"codigo": 1, "lineas": [t("firma.fallo", detalle=str(exc))]}
        sig = Path(tmp) / "mensaje.sig"
        if r.returncode != 0 or not sig.is_file():
            if _sin_soporte(r.stderr):
                return {"codigo": 3, "disponible": False, "lineas": [t("firma.sin_soporte")]}
            detalle = (r.stderr.decode("utf-8", "replace").strip().splitlines() or [f"codigo {r.returncode}"])[-1]
            return {"codigo": 1, "lineas": [t("firma.fallo", detalle=detalle)]}
        armada = sig.read_text(encoding="ascii", errors="replace").replace("\r\n", "\n").strip()
    datos = leer_firma_ssh(armada)
    if datos is None or datos["namespace"] != NAMESPACE:
        return {"codigo": 1, "lineas": [t("firma.fallo", detalle="firma SSH ilegible")]}
    registro = {"version": VERSION, "tipo": "decision", "decision": dec_id, "sha256": sha, "namespace": NAMESPACE,
                "firmante": firmante, "fecha": fecha, "clave": datos["clave"], "huella": datos["huella"],
                "firma": armada}
    m._append_jsonl_atomic(root / "memoria" / FIRMAS, [m.jsonl_line(registro)])
    return {"codigo": 0, "firma": registro,
            "lineas": [t("firma.firmada", id=dec_id, firmante=firmante, huella=datos["huella"])]}


# ---------------------------------------------------------------- verificar
def _estructura_valida(f: dict | None) -> bool:
    if not isinstance(f, dict) or f.get("version") != VERSION or f.get("tipo") != "decision":
        return False
    if f.get("namespace") != NAMESPACE or set(f) != {"version", "tipo", "decision", "sha256", "namespace", "firmante",
                                                     "fecha", "clave", "huella", "firma"}:
        return False
    if not all(isinstance(f.get(k), str) and f[k] for k in ("decision", "sha256", "firmante", "fecha", "clave",
                                                             "huella", "firma")):
        return False
    return bool(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) and FIRMANTE_RE.match(f["firmante"])
                and re.fullmatch(r"\d{4}-\d{2}-\d{2}", f["fecha"]))


def comprobar(f: dict | None, decisiones: dict[str, dict], exe: str | None, firmantes: str = "") -> str:
    """Estado de una firma: valida, alterada, firma_invalida, corrupta, decision_no_existe o no_comprobada."""
    if not _estructura_valida(f):
        return "corrupta"
    datos = leer_firma_ssh(f["firma"])
    if datos is None or datos["namespace"] != NAMESPACE or datos["clave"] != f["clave"] \
            or datos["huella"] != f["huella"]:
        return "firma_invalida"
    rec = decisiones.get(f["decision"])
    if rec is None:
        return "decision_no_existe"
    if huella_decision(rec) != f["sha256"]:
        return "alterada"
    if not exe:
        return "no_comprobada"
    with tempfile.TemporaryDirectory(prefix="certeza-firma-") as tmp:
        sig = Path(tmp) / "firma.sig"
        sig.write_bytes((f["firma"] + "\n").encode("ascii", "replace"))
        lista = Path(firmantes) if firmantes else Path(tmp) / "allowed_signers"
        if not firmantes:
            lista.write_text(f'{f["firmante"]} namespaces="{NAMESPACE}" {f["clave"]}\n', encoding="utf-8")
        try:
            r = _ejecutar([exe, "-Y", "verify", "-f", str(lista), "-I", f["firmante"], "-n", NAMESPACE,
                           "-s", str(sig)], input=mensaje(f["decision"], f["sha256"], f["firmante"], f["fecha"]))
        except (OSError, subprocess.TimeoutExpired):
            return "no_comprobada"
    if r.returncode == 0:
        return "valida"
    return "no_comprobada" if _sin_soporte(r.stderr) else "firma_invalida"


def verificar(m, root: Path, ref: str | None, firmantes: str = "") -> dict:
    firmas = _leer_firmas(root)
    decisiones = _decisiones(m, root)
    if ref:
        firmadas = {f["decision"] for _, f in firmas if f and isinstance(f.get("decision"), str)}
        dec_id = _resolver(set(decisiones) | firmadas, ref) or ref
        firmas = [(n, f) for n, f in firmas if f and f.get("decision") == dec_id]
        if not firmas:
            return {"codigo": 1, "resultados": [{"decision": dec_id, "estado": "sin_firma"}],
                    "lineas": [t("firma.sin_firma", id=dec_id)]}
    elif not firmas:
        return {"codigo": 0, "resultados": [], "lineas": [t("firma.ninguna")]}
    if firmantes and not Path(firmantes).is_file():
        return {"codigo": 2, "lineas": [t("firma.falta_firmantes", ruta=firmantes)]}
    exe = ssh_keygen()
    resultados, lineas = [], []
    for n, f in firmas:
        estado = comprobar(f, decisiones, exe, firmantes)
        dec_id = f.get("decision", "?") if isinstance(f, dict) else "?"
        resultados.append({"linea": n, "decision": dec_id, "estado": estado,
                           "firmante": f.get("firmante") if isinstance(f, dict) else None,
                           "huella": f.get("huella") if isinstance(f, dict) else None})
        if estado == "valida":
            clave = "firma.valida_lista" if firmantes else "firma.valida"
            lineas.append(t(clave, id=dec_id, firmante=f["firmante"], huella=f["huella"]))
        else:
            lineas.append(t(f"firma.{estado}", id=dec_id, linea=n))
    validas = sum(1 for r in resultados if r["estado"] == "valida")
    lineas.append(t("firma.resumen", validas=validas, total=len(resultados)))
    if validas and not firmantes:
        lineas.append(t("firma.sin_lista"))
    if any(r["estado"] == "no_comprobada" for r in resultados):
        lineas.insert(0, t("firma.sin_ssh_keygen") if not exe else t("firma.sin_soporte"))
    if any(r["estado"] in FALLOS for r in resultados):
        codigo = 1
    elif any(r["estado"] == "no_comprobada" for r in resultados):
        codigo = 3
    else:
        codigo = 0
    integras = codigo == 0
    if integras and not firmantes:
        codigo = SIN_AUTORIZAR  # B4: integridad bien, pero nadie ha dicho quien puede firmar; un script no lo da por bueno
    return {"codigo": codigo, "ok": integras, "autorizada": bool(firmantes) and integras,
            "resultados": resultados, "lineas": lineas}
