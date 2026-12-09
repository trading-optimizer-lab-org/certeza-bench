"""Backend de nube en memoria (misma interfaz que GitHubBackend/S3Backend) para probar la sincronizacion."""
from __future__ import annotations

from nube.backends import AlreadyExists, NotFound, OfflineError, RemoteObj


class FakeBackend:
    def __init__(self, visibilidad: str = "privado"):
        self.objs: dict[tuple[str, str], bytes] = {}
        self.visibilidad = visibilidad
        self.offline = False
        self.borrados: list[str] = []
        self.subidos: list[str] = []
        self.antes_de_subir = None  # callback(rid, name) para simular carreras
        # Corte inyectable: la llamada numero `fallar_en` (contando get, put_new y list_project) falla con
        # OfflineError. Con `fallar_tras_guardar`, si esa llamada es put_new, el objeto SI queda guardado
        # (se pierde la respuesta, como un corte de red tras la subida).
        self.fallar_en: int | None = None
        self.fallar_tras_guardar = False
        self.llamadas = 0

    def _net(self):
        if self.offline:
            raise OfflineError("sin red (simulado)")

    def _corte(self) -> bool:
        self.llamadas += 1
        return self.fallar_en is not None and self.llamadas == self.fallar_en

    def list_project(self, rid):
        self._net()
        if self._corte():
            raise OfflineError("corte simulado al listar")
        return sorted(RemoteObj(n, len(d)) for (r, n), d in self.objs.items() if r == rid)

    def get(self, rid, name):
        self._net()
        if self._corte():
            raise OfflineError("corte simulado al bajar")
        if (rid, name) not in self.objs:
            raise NotFound(name)
        return self.objs[(rid, name)]

    def put_new(self, rid, name, data):
        self._net()
        corte = self._corte()
        if corte and not self.fallar_tras_guardar:
            raise OfflineError("corte simulado al subir")
        if self.antes_de_subir:
            cb, self.antes_de_subir = self.antes_de_subir, None
            cb(rid, name)
        if (rid, name) in self.objs:
            raise AlreadyExists(name)
        self.objs[(rid, name)] = bytes(data)
        self.subidos.append(name)
        if corte:
            raise OfflineError("corte simulado tras guardar la subida")

    def delete(self, rid, name):
        self._net()
        self.objs.pop((rid, name), None)
        self.borrados.append(name)

    def visibility(self):
        self._net()
        return self.visibilidad

    def set_timeout(self, seconds):
        pass

    def close(self):
        pass

    def revs(self, rid):
        return sorted(n for (r, n) in self.objs if r == rid and n.startswith("r-"))
