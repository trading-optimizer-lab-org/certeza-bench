"""Un unico punto de entrada al motor de certeza (paquete base, fijado a la misma version).

certeza-server usa funciones internas del motor (Ctx con conexion, index_verified, construir_decision...): por eso
fija `certeza==` exacta y tiene pruebas de contrato. Aqui no se carga ONNX: el motor solo lo hace al consultar, y en
el servidor siempre a traves del servicio de modelos.
"""
from __future__ import annotations

import mcp_accesos  # noqa: F401  (clientInfo saneado, como en el registro de accesos local)
import mcp_server  # noqa: F401  (constantes del protocolo MCP: versiones, _meta, serverInfo)
import mcp_tools  # noqa: F401  (catalogo, validador, formato de ask y barrera de secretos)
import mcp_workspace as ws  # noqa: F401  (reglas de rutas y limites del MCP local)
import registro
from motor._version import VERSION  # noqa: F401
from nube import paquete  # noqa: F401  (formato de paquete compatible con la nube)

motor = registro.cargar_motor()
