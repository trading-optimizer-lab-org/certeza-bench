"""`certeza cliente`: listar, estado y borrado criptografico de un cliente (F33 + F46).

La logica esta en nube/claves_cliente.py. Este comando la ensena: con `--simular` dice exactamente que se
borraria y que quedaria (MEM2, bloque comun, Git) sin tocar nada; sin `--simular` borra, informa con
honestidad de los restos y deja un certificado local en memoria/.mem/certificados-borrado/.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from comandos import i18n, raiz

MENSAJES_CLIENTE = {
    "es": {
        "cliente.ayuda": "Clientes del proyecto: listar, estado o borrar (borrado criptografico por cliente)",
        "cliente.falta_id": "[ERROR] Indica el cliente: certeza cliente {accion} <id>",
        "cliente.cliente_invalido": "[ERROR] '{cliente}' no es un nombre de carpeta de cliente valido.",
        "cliente.sin_memoria": "[ERROR] {carpeta} no tiene memoria/. Montala con: certeza montar \"{carpeta}\"",
        "cliente.falta_confirmacion": "[ERROR] Purgar el historico borra revisiones antiguas de la nube. Para "
                                      "confirmarlo, repite con: --purgar-historico --confirmar {cliente}",
        "cliente.ocupado": "[ERROR] Otra sincronizacion de este proyecto esta en curso; repite en un momento.",
        "cliente.configuracion": "[ERROR] Configuracion de la nube: {detalle}. No se ha tocado nada.",
        "cliente.sin_red": "[ERROR] Sin red ({detalle}). No se ha tocado nada: repite la orden.",
        "cliente.error": "[ERROR] No se ha completado: {detalle}. Repite la orden: cada paso se puede reanudar.",
        "cliente.lista_vacia": "No hay carpetas de cliente en memoria/clientes/ ni en memoria/notas/clientes/.",
        "cliente.lista_item": "  {cliente}: {estado}",
        "cliente.con_clave": "con clave propia en la nube",
        "cliente.sin_clave": "sin clave propia todavia (se crea en la proxima subida)",
        "cliente.solo_local": "solo local",
        "cliente.simulacion": "Simulacion del borrado de {cliente}: no se ha tocado nada.",
        "cliente.estado": "Estado del cliente {cliente}:",
        "cliente.inv.local": "Archivos locales del cliente: {n}. Copias en respaldos o conflictos: {r}.",
        "cliente.inv.clave": "Clave de datos del cliente en el llavero: {kid}. Al borrar se destruye.",
        "cliente.inv.sin_clave": "El cliente no tiene clave de datos propia en el llavero.",
        "cliente.inv.mem3": "Revisiones MEM3 con bloque propio del cliente: {n}. Al borrar quedan ilegibles.",
        "cliente.inv.llaveros": "Versiones del llavero en {destino}: {n}. Al borrar solo queda la nueva.",
        "cliente.inv.sin_nube": "Nube: {motivo}. Solo se borra en local.",
        "cliente.resto.mem2": "[AVISO] {n} revision(es) MEM2 o MEM1 de la nube contienen archivos de este cliente "
                              "({revs}). Siguen legibles con la clave maestra heredada: el borrado criptografico NO "
                              "las cubre. Para borrarlas: certeza cliente borrar {cliente} --purgar-historico "
                              "--confirmar {cliente}",
        "cliente.resto.mem3_comun": "[AVISO] {n} revision(es) MEM3 anteriores a las claves por cliente guardan este "
                                    "cliente en el bloque comun ({revs}). Siguen legibles con la clave comun. Se "
                                    "borran con --purgar-historico, salvo la cabeza actual: sincroniza y repite.",
        "cliente.resto.no_comprobadas": "[AVISO] {n} revision(es) no se pudieron comprobar ({revs}): pueden "
                                        "contener datos de este cliente.",
        "cliente.resto.git": "[AVISO] El historial de Git tiene {n} commit(s) con archivos de este cliente ({s} "
                             "siguen en seguimiento). Git no se reescribe solo. Para purgarlo: git filter-repo "
                             "--invert-paths {rutas} y despues git push --force --all. Los clones y copias de otras "
                             "personas conservan su copia.",
        "cliente.resto.otros_equipos": "[AVISO] Otros equipos que ya bajaron este cliente conservan su copia local "
                                       "y su copia del llavero con la clave. En cada uno ejecuta tambien: certeza "
                                       "cliente borrar {cliente}. Desde ahora su carpeta no se vuelve a subir.",
        "cliente.resto.nube_sin_comprobar": "[AVISO] Este proyecto ya se sincronizo con la nube, pero ahora no "
                                            "se ha podido comprobar ({motivo}). Las copias del cliente en la nube "
                                            "siguen ahi. Para destruir su clave, repite la orden con la nube "
                                            "disponible.",
        "cliente.resto.historial_externo": "[AVISO] {destinos}: ese destino puede guardar versiones antiguas "
                                           "(versionado de S3 o historial del servicio de sincronizacion) que "
                                           "certeza no puede borrar ni comprobar. Revisalas y borralas alli.",
        "cliente.resto.documentos": "[AVISO] {n} documento(s) de memoria/documentos/ nombran a este cliente "
                                    "({docs}). No se borran solos y el indice los sigue sirviendo: revisalos.",
        "cliente.resto.ninguno": "No hay restos conocidos en MEM2, en el bloque comun ni en Git.",
        "cliente.hecho.clave": "[OK] Clave de datos {kid} destruida: {n} revision(es) MEM3 del cliente ya son "
                               "ilegibles.",
        "cliente.hecho.sin_clave": "Este cliente no tenia clave propia en la nube: no habia bloques MEM3 que destruir.",
        "cliente.hecho.llaveros": "[OK] Llaveros anteriores borrados en {destino}: {n}.",
        "cliente.hecho.pendientes": "[ERROR] En {destino} quedan llaveros antiguos que pueden tener la clave: "
                                    "{nombres}. Repite la orden para terminar.",
        "cliente.hecho.locales": "[OK] Archivos locales borrados: {n}. Copias borradas en respaldos o conflictos: {r}.",
        "cliente.hecho.reindexado": "[OK] Indice actualizado.",
        "cliente.hecho.historico": "[OK] Revisiones antiguas borradas de la nube: {n}.",
        "cliente.hecho.total": "Garantia: total. No queda ninguna copia legible conocida de este cliente.",
        "cliente.hecho.parcial": "Garantia: parcial. Lo cifrado con la clave del cliente ya no se abre con el "
                                 "llavero de la nube, pero quedan los restos indicados arriba.",
        "cliente.hecho.certificado": "Certificado: {ruta}",
    },
    "en": {
        "cliente.ayuda": "Project clients: list, status or delete (per-client crypto-shredding)",
        "cliente.falta_id": "[ERROR] Give the client: certeza cliente {accion} <id>",
        "cliente.cliente_invalido": "[ERROR] '{cliente}' is not a valid client folder name.",
        "cliente.sin_memoria": "[ERROR] {carpeta} has no memoria/. Set it up with: certeza init \"{carpeta}\"",
        "cliente.falta_confirmacion": "[ERROR] Purging history deletes old revisions from the cloud. To confirm, "
                                      "repeat with: --purgar-historico --confirmar {cliente}",
        "cliente.ocupado": "[ERROR] Another sync of this project is running; try again in a moment.",
        "cliente.configuracion": "[ERROR] Cloud configuration: {detalle}. Nothing was touched.",
        "cliente.sin_red": "[ERROR] Offline ({detalle}). Nothing was touched: repeat the command.",
        "cliente.error": "[ERROR] Not completed: {detalle}. Repeat the command: every step can be resumed.",
        "cliente.lista_vacia": "No client folders in memoria/clientes/ or memoria/notas/clientes/.",
        "cliente.lista_item": "  {cliente}: {estado}",
        "cliente.con_clave": "own key in the cloud",
        "cliente.sin_clave": "no own key yet (created on the next upload)",
        "cliente.solo_local": "local only",
        "cliente.simulacion": "Dry run of deleting {cliente}: nothing was touched.",
        "cliente.estado": "Status of client {cliente}:",
        "cliente.inv.local": "Local client files: {n}. Copies in backups or conflicts: {r}.",
        "cliente.inv.clave": "Client data key in the keyring: {kid}. Deleting destroys it.",
        "cliente.inv.sin_clave": "The client has no own data key in the keyring.",
        "cliente.inv.mem3": "MEM3 revisions with the client's own block: {n}. Deleting makes them unreadable.",
        "cliente.inv.llaveros": "Keyring versions in {destino}: {n}. Deleting keeps only the new one.",
        "cliente.inv.sin_nube": "Cloud: {motivo}. Only local data is deleted.",
        "cliente.resto.mem2": "[WARNING] {n} MEM2 or MEM1 cloud revision(s) contain files of this client ({revs}). "
                              "They stay readable with the inherited master key: crypto-shredding does NOT cover "
                              "them. To delete them: certeza cliente borrar {cliente} --purgar-historico "
                              "--confirmar {cliente}",
        "cliente.resto.mem3_comun": "[WARNING] {n} MEM3 revision(s) older than per-client keys keep this client in "
                                    "the common block ({revs}). They stay readable with the common key. "
                                    "--purgar-historico deletes them, except the current head: sync and repeat.",
        "cliente.resto.no_comprobadas": "[WARNING] {n} revision(s) could not be checked ({revs}): they may hold "
                                        "data of this client.",
        "cliente.resto.git": "[WARNING] Git history has {n} commit(s) with files of this client ({s} still "
                             "tracked). Git is not rewritten automatically. To purge it: git filter-repo "
                             "--invert-paths {rutas} and then git push --force --all. Other people's clones keep "
                             "their copy.",
        "cliente.resto.otros_equipos": "[WARNING] Other machines that already pulled this client keep their local "
                                       "copy and their keyring copy with the key. On each of them also run: certeza "
                                       "cliente borrar {cliente}. From now on their folder is not uploaded again.",
        "cliente.resto.nube_sin_comprobar": "[WARNING] This project was synced to the cloud before, but the "
                                            "cloud could not be checked now ({motivo}). The client's copies in the "
                                            "cloud are still there. To destroy its key, run the command again with "
                                            "the cloud available.",
        "cliente.resto.historial_externo": "[WARNING] {destinos}: that destination may keep old versions (S3 "
                                           "versioning or the sync service history) that certeza can neither "
                                           "delete nor check. Review and delete them there.",
        "cliente.resto.documentos": "[WARNING] {n} document(s) in memoria/documentos/ name this client ({docs}). "
                                    "They are not deleted automatically and the index still serves them: review them.",
        "cliente.resto.ninguno": "No known leftovers in MEM2, in the common block or in Git.",
        "cliente.hecho.clave": "[OK] Data key {kid} destroyed: {n} MEM3 revision(s) of the client are now unreadable.",
        "cliente.hecho.sin_clave": "This client had no own key in the cloud: there were no MEM3 blocks to destroy.",
        "cliente.hecho.llaveros": "[OK] Old keyrings deleted in {destino}: {n}.",
        "cliente.hecho.pendientes": "[ERROR] {destino} still has old keyrings that may hold the key: {nombres}. "
                                    "Repeat the command to finish.",
        "cliente.hecho.locales": "[OK] Local files deleted: {n}. Copies deleted in backups or conflicts: {r}.",
        "cliente.hecho.reindexado": "[OK] Index updated.",
        "cliente.hecho.historico": "[OK] Old revisions deleted from the cloud: {n}.",
        "cliente.hecho.total": "Guarantee: full. No known readable copy of this client remains.",
        "cliente.hecho.parcial": "Guarantee: partial. What the client key encrypted is unrecoverable, but the "
                                 "leftovers above remain.",
        "cliente.hecho.certificado": "Certificate: {ruta}",
    },
}
for _lang, _msgs in MENSAJES_CLIENTE.items():
    i18n.MENSAJES.setdefault(_lang, {}).update(_msgs)

t = i18n.t


def registrar(sub) -> None:
    p = sub.add_parser("cliente", aliases=["client"], help=t("cliente.ayuda"))
    p.add_argument("accion", choices=["listar", "estado", "borrar"])
    p.add_argument("id", nargs="?", default=None, help="Carpeta del cliente (memoria/clientes/<id>/)")
    p.add_argument("--carpeta", default=".", help="Proyecto con memoria/ (por defecto, la carpeta actual)")
    p.add_argument("--simular", "--dry-run", action="store_true", help="Solo ensena que se borraria y que quedaria")
    p.add_argument("--purgar-historico", action="store_true",
                   help="Borra tambien las revisiones MEM2 y MEM3 antiguas con el cliente (pide --confirmar <id>)")
    p.add_argument("--confirmar", default="", help="Repite el id del cliente para confirmar --purgar-historico")
    p.add_argument("--json", action="store_true")


def _lista(revs) -> str:
    revs = list(revs)
    return ", ".join(revs[:5]) + (f" (+{len(revs) - 5})" if len(revs) > 5 else "")


def _restos(cliente: str, mem2, comun, no_comp, git_commits, git_seguidos, git_rutas, nube: bool,
            sin_comprobar: str = "", historial_externo=(), documentos=()) -> list[str]:
    out = []
    if sin_comprobar:
        out.append(t("cliente.resto.nube_sin_comprobar", motivo=sin_comprobar))
    if mem2:
        out.append(t("cliente.resto.mem2", n=len(mem2), revs=_lista(mem2), cliente=cliente))
    if comun:
        out.append(t("cliente.resto.mem3_comun", n=len(comun), revs=_lista(comun)))
    if no_comp:
        out.append(t("cliente.resto.no_comprobadas", n=len(no_comp), revs=_lista(no_comp)))
    if git_commits:
        rutas = " ".join(f"--path {r}/" for r in git_rutas)
        out.append(t("cliente.resto.git", n=len(git_commits), s=git_seguidos, rutas=rutas))
    if historial_externo:
        out.append(t("cliente.resto.historial_externo", destinos=", ".join(historial_externo)))
    if documentos:
        out.append(t("cliente.resto.documentos", n=len(documentos), docs=_lista(documentos)))
    if not out:
        out.append(t("cliente.resto.ninguno"))
    if nube:
        out.append(t("cliente.resto.otros_equipos", cliente=cliente))
    return out


def lineas_inventario(inv: dict, titulo: str) -> list[str]:
    out = [titulo, t("cliente.inv.local", n=len(inv["local"]), r=len(inv["restos_locales"]))]
    nube = inv["nube"]
    if not nube.get("configurada"):
        out.append(t("cliente.inv.sin_nube", motivo=nube.get("motivo", "")))
    else:
        kid = nube.get("clave_cliente")
        out.append(t("cliente.inv.clave", kid=kid) if kid else t("cliente.inv.sin_clave"))
        out.append(t("cliente.inv.mem3", n=len(nube.get("mem3_bloque") or [])))
        for destino, nombres in (nube.get("llaveros") or {}).items():
            out.append(t("cliente.inv.llaveros", destino=destino, n=len(nombres)))
    git = inv["git"]
    out += _restos(inv["cliente"], nube.get("mem2") or [], nube.get("mem3_comun") or [],
                   nube.get("no_comprobadas") or [], git.get("commits") or [], git.get("seguidos", 0),
                   git.get("rutas") or [], bool(nube.get("configurada")),
                   nube.get("motivo", "") if nube.get("sin_comprobar") else "",
                   nube.get("historial_externo") or [], inv.get("documentos") or [])
    return out


def resumen(cert: dict) -> list[str]:
    """Resumen legible del certificado (va dentro de el): sin nombres de archivo ni contenidos."""
    out = []
    if cert["nube"]:
        if cert.get("clave_destruida"):
            out.append(t("cliente.hecho.clave", kid=cert["clave_destruida"], n=len(cert["mem3_irrecuperables"])))
        else:
            out.append(t("cliente.hecho.sin_clave"))
        for destino, nombres in sorted((cert.get("llaveros_purgados") or {}).items()):
            out.append(t("cliente.hecho.llaveros", destino=destino, n=len(nombres)))
        for destino, nombres in sorted((cert.get("llaveros_pendientes") or {}).items()):
            out.append(t("cliente.hecho.pendientes", destino=destino, nombres=", ".join(nombres)))
        if cert.get("historico_purgado"):
            out.append(t("cliente.hecho.historico", n=len(cert["historico_purgado"])))
    out.append(t("cliente.hecho.locales", n=cert["locales_borrados"], r=cert["restos_locales_borrados"]))
    if cert.get("reindexado"):
        out.append(t("cliente.hecho.reindexado"))
    r = cert["restos"]
    out += _restos(cert["cliente"], r["mem2"], r["mem3_bloque_comun"], r["no_comprobadas"], r["git_commits"],
                   r["git_seguidos"], r.get("git_rutas") or [], bool(r.get("otros_equipos")),
                   cert.get("nube_motivo", "") if r.get("nube_sin_comprobar") else "",
                   r.get("historial_externo") or [], r.get("documentos") or [])
    out.append(t("cliente.hecho.total") if cert["garantia"] == "total" else t("cliente.hecho.parcial"))
    return out


def _cc():
    from nube import claves_cliente

    return claves_cliente


def borrar(root: Path, cliente: str, *, simular: bool = False, purgar_historico: bool = False, confirmar: str = "",
           cfg: dict | None = None, backend=None) -> dict:
    """Borra (o simula borrar) un cliente y anade `lineas` legibles al resultado."""
    res = _cc().borrar(root, cliente, simular=simular, purgar_historico=purgar_historico, confirmar=confirmar,
                       cfg=cfg, backend=backend, resumir=resumen)
    accion = res["accion"]
    if accion == "simulado":
        res["lineas"] = lineas_inventario(res["inventario"], t("cliente.simulacion", cliente=cliente))
    elif accion == "borrado":
        res["lineas"] = [*res["certificado_datos"]["resumen"], t("cliente.hecho.certificado", ruta=res["certificado"])]
    else:
        res["lineas"] = [t(f"cliente.{accion}", cliente=cliente, carpeta=root, detalle=res.get("detalle", ""))]
    return res


def estado(root: Path, cliente: str, *, cfg: dict | None = None, backend=None) -> dict:
    res = borrar(root, cliente, simular=True, cfg=cfg, backend=backend)
    if res["accion"] == "simulado":
        res["accion"] = "estado"
        res["lineas"] = lineas_inventario(res["inventario"], t("cliente.estado", cliente=cliente))
    return res


def listar(root: Path, *, cfg: dict | None = None, backend=None) -> dict:
    cc = _cc()
    from nube import config as cf
    from registro import remote_id_de

    locales = cc.locales_de_clientes(root)
    claves = None
    rid = remote_id_de(root)
    own = backend is None
    try:
        cfg, backend, _ = cc._cargar_nube(cfg, backend, root)
        if cfg and rid:
            llavero = cc._mas_reciente(backend, cfg, cf.vault_id(cfg))
            claves = cc.claves_de(llavero, rid) if llavero else {}
    except Exception:  # sin red o sin permiso: se lista lo local
        claves = None
    finally:
        if own and backend is not None and hasattr(backend, "close"):
            backend.close()
    clientes = [{"cliente": s, "clave": None if claves is None else s in claves} for s in locales]
    lineas = [t("cliente.lista_item", cliente=c["cliente"],
                estado=t("cliente.solo_local") if c["clave"] is None else
                t("cliente.con_clave") if c["clave"] else t("cliente.sin_clave")) for c in clientes]
    return {"codigo": 0, "accion": "listado", "clientes": clientes, "lineas": lineas or [t("cliente.lista_vacia")]}


def ejecutar(args) -> None:
    m = raiz().motor()
    root = m.find_project_root(Path(args.carpeta).resolve())
    if not (root / "memoria").is_dir():
        res = {"codigo": 4, "accion": "sin_memoria", "lineas": [t("cliente.sin_memoria", carpeta=root)]}
    elif args.accion == "listar":
        res = listar(root)
    elif not args.id:
        res = {"codigo": 2, "accion": "falta_id", "lineas": [t("cliente.falta_id", accion=args.accion)]}
    elif args.accion == "estado":
        res = estado(root, args.id)
    else:
        res = borrar(root, args.id, simular=args.simular, purgar_historico=args.purgar_historico,
                     confirmar=args.confirmar)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    else:
        for linea in res.get("lineas", []):
            print(linea)
    sys.exit(res["codigo"])
