"""Cuotas por espacio con el coste real: pares (consulta, trozo) que puntua el reranker.

Cada `ask` reserva su peor caso antes de ejecutarse: RERANK_BUDGET pares por cada formulacion (la original y sus
reformulaciones `alt`). `ASK_MAX_ALTS` del motor es 5 por consulta; aqui cada espacio tiene su propio tope de
reformulaciones (`max_alts`), asi un cliente no multiplica por 6 el coste de cada pregunta.
Contadores en memoria del proceso principal: valen para un contenedor (fase 1). Con varios nodos irian a Valkey.
"""
from __future__ import annotations

import threading
import time

from .motor_ref import motor

ESCRITURAS_MINUTO = 120
FALLOS_MINUTO = 20


class CuotaExcedida(Exception):
    def __init__(self, code: str, reintentar_s: int = 0):
        super().__init__(code)
        self.code = code
        self.reintentar_s = reintentar_s


def coste_ask(n_alts: int) -> int:
    return int(motor.RERANK_BUDGET) * (1 + n_alts)


class Cuotas:
    def __init__(self, reloj=time.time):
        self.reloj = reloj
        self._lock = threading.Lock()
        self._dia: dict[str, tuple[int, int]] = {}  # espacio -> (dia, pares)
        self._minuto: dict[str, tuple[int, int]] = {}  # espacio -> (minuto, pares)
        self._escrituras: dict[str, tuple[int, int]] = {}  # espacio -> (minuto, escrituras)
        self._fallos: dict[tuple[str, str], tuple[int, int]] = {}  # (ip, cubo) -> (minuto, intentos sin verificar)

    def comprobar_alts(self, alts: list, limites: dict) -> None:
        tope = min(int(limites.get("max_alts", 2)), int(motor.ASK_MAX_ALTS))
        if len(alts) > tope:
            raise CuotaExcedida("ALTS_LIMIT")

    def reservar(self, espacio: str, pares: int, limites: dict) -> None:
        ahora = self.reloj()
        dia, minuto = int(ahora // 86400), int(ahora // 60)
        with self._lock:
            d = self._dia.get(espacio)
            usados_d = d[1] if d and d[0] == dia else 0
            m = self._minuto.get(espacio)
            usados_m = m[1] if m and m[0] == minuto else 0
            if usados_d + pares > int(limites["pares_dia"]):
                raise CuotaExcedida("QUOTA_DAY", int(86400 - ahora % 86400))
            if usados_m + pares > int(limites["pares_minuto"]):
                raise CuotaExcedida("QUOTA_MINUTE", int(60 - ahora % 60) or 1)
            self._dia[espacio] = (dia, usados_d + pares)
            self._minuto[espacio] = (minuto, usados_m + pares)

    def _ventana(self, tabla: dict, clave: str, tope: int, code: str, sumar: bool) -> None:
        ahora = self.reloj()
        minuto = int(ahora // 60)
        with self._lock:
            prev = tabla.get(clave)
            n = prev[1] if prev and prev[0] == minuto else 0
            if sumar:
                if n >= tope:
                    raise CuotaExcedida(code, int(60 - ahora % 60) or 1)
                tabla[clave] = (minuto, n + 1)
            elif n >= tope:
                raise CuotaExcedida(code, int(60 - ahora % 60) or 1)
            if len(tabla) > 100000:  # contadores de minutos pasados: se vacian de golpe
                tabla.clear()

    def reservar_escritura(self, espacio: str) -> None:
        """Escrituras por minuto y espacio (decide reescribe decisiones.jsonl entero; importar pesa mucho)."""
        self._ventana(self._escrituras, espacio, ESCRITURAS_MINUTO, "WRITE_QUOTA", True)

    def reservar_intento(self, ip: str, cubo: str) -> None:
        """Antes de calcular scrypt, de forma atomica: cada (IP real, cubo de la credencial) tiene FALLOS_MINUTO
        intentos sin verificar por minuto. Una rafaga en paralelo no pasa del tope porque se reserva antes de
        calcular. El cubo sale de `Control.cubo`: las claves inventadas no gastan el cupo de una clave real."""
        self._ventana(self._fallos, (ip, cubo), FALLOS_MINUTO, "TOO_MANY_FAILURES", True)

    def devolver_intento(self, ip: str, cubo: str) -> None:
        """La credencial resulto valida (o el fallo no era de credencial): no cuenta como fallo."""
        minuto = int(self.reloj() // 60)
        with self._lock:
            prev = self._fallos.get((ip, cubo))
            if prev and prev[0] == minuto and prev[1] > 0:
                self._fallos[(ip, cubo)] = (minuto, prev[1] - 1)

    def uso(self, espacio: str) -> dict:
        ahora = self.reloj()
        d = self._dia.get(espacio)
        m = self._minuto.get(espacio)
        return {"pares_dia": d[1] if d and d[0] == int(ahora // 86400) else 0,
                "pares_minuto": m[1] if m and m[0] == int(ahora // 60) else 0}
