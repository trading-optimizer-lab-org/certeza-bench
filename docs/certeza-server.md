# certeza-server

Versión opcional de certeza para varios usuarios: una API web y un MCP remoto sobre el mismo motor que usas en local.
Es un **paquete aparte** (`servidor/`, distribución `certeza-server`): el paquete base `certeza` sigue sin
dependencias ni servidores.

## Lo que hay que saber antes

- **No es cifrado de extremo a extremo.** El servidor ve el texto de las notas mientras busca: BM25 y el reranker no
  funcionan sobre datos cifrados. Si necesitas que nadie más que tú vea tu memoria, usa certeza en local con
  `certeza nube`, que cifra con AES-256-GCM antes de subir.
- **La privacidad viene de alojarlo tú.** Un contenedor en tu máquina o en un servidor tuyo, con disco cifrado y, si
  quieres copias, Litestream hacia un bucket tuyo (cifrado en el bucket).
- **Mismas respuestas que en local.** Mismo FTS5, mismo BM25 y mismo orden de indexado. Prueba de contrato: las 345
  preguntas del Duro v2 dan la misma salida por el servidor que por `mem.py ask` (capa léxica, sin modelos); la capa
  semántica la cubre el A/B pareado del motor en Turbo CI.

## Cómo está hecho

- **Una base SQLite por espacio**: `tenants/<uuid>/memoria.sqlite`. Dentro van los archivos fuente (ruta y bytes, el
  mismo formato que el paquete de la nube) y el índice del motor. Un espacio por base también por calidad: con una
  tabla compartida, el IDF de BM25 mezclaría a todos los clientes.
- **El espacio sale solo de la credencial.** Ninguna petición trae rutas de disco ni ids de espacio.
- **Conexiones blindadas**: `mode=rw`, `trusted_schema=OFF` y un autorizador que prohíbe `ATTACH`, `DETACH` y la
  carga de extensiones.
- **Procesos, no hilos.** Un grupo de procesos de un solo trabajador; cada espacio va siempre al mismo proceso (caché
  caliente y escrituras en orden). Ningún estado del motor se comparte entre hilos.
- **Escrituras en una transacción**: fuentes, índice y generación juntos. Las decisiones usan la parte pura de
  `add_decision` (`construir_decision`) dentro de esa transacción. Los vectores se calculan después, en el paso de
  escritura: una consulta nunca se queda esperando a indexar.
- **Servicio de modelos aparte.** Los procesos de la API nunca cargan ONNX (`MEM_NO_LOCAL_ONNX=1`): usan el
  trabajador de modelos, con el reto HMAC de siempre. Por defecto es el trabajador local del contenedor en
  127.0.0.1; con `MEM_WORKER_ADDR=host:puerto` y `MEM_WORKER_TOKEN_FILE` apunta a otro contenedor en una red privada
  (ese contenedor arranca el trabajador con `MEM_WORKER_BIND`, `MEM_WORKER_PORT` y el mismo archivo de token). El
  contenedor de la API necesita la carpeta de modelos montada en solo lectura: comprueba que existen y lee su huella.
- **Acceso**: claves de API `cz_<id>_<secreto>` guardadas solo como hash scrypt, con permiso `lectura`, `escritura`,
  `confirmar` o `admin` por espacio (ver «Permisos»). Opcional: tokens JWT de un proveedor OAuth 2.1 externo (Keycloak, Zitadel, Auth0) con PyJWT; certeza
  solo valida, nunca emite tokens. Anuncia los metadatos del recurso protegido (RFC 9728).
- **Cuotas por coste real**: cada `ask` reserva 15 pares de reranker por formulación (la original y sus `alt`), con
  topes por día y por minuto y un máximo de reformulaciones por espacio. Los contadores viven en el proceso principal:
  valen para un contenedor.
- **Secretos**: lo que parezca una clave se rechaza al escribir (`422 SECRET_BLOCKED`) y nunca sale en una respuesta.

## API

| Ruta | Permiso | Qué hace |
|---|---|---|
| `GET /salud` | ninguno | Estado y versión |
| `POST /v1/ask` | lectura | `{"q": "...", "alt": [...]}` -> `{"estado", "banda", "ids", "texto"}` |
| `POST /v1/expand` | lectura | `{"id": "...", "q": "..."}` -> `{"texto"}` |
| `POST /v1/decide` | escritura | `{"titulo", "decision", "motivo", "clave", "descartado", "sustituye", "responde_a", "agente"}` -> `{"id", "reutilizada", "confianza"}`. Entra en cuarentena |
| `GET /v1/notas` | lectura | Listado de `memoria/`: `{"notas": [{"ruta", "tipo", "tamano", "etag", "actualizado", "confianza"}]}` (`confianza` solo en notas) |
| `GET /v1/notas/{ruta}` | lectura | Bytes del archivo con su `ETag` |
| `PUT /v1/notas/{ruta}` | escritura | Guarda un archivo bajo `memoria/` (p. ej. `notas/cliente.md`, `estado.md`). `If-Match` opcional. Devuelve `ETag`. Con `escritura`, las notas entran en cuarentena. Los archivos de control nunca se escriben sueltos |
| `DELETE /v1/notas/{ruta}` | escritura | Lo borra. `If-Match` opcional |
| `GET /v1/decisiones` | lectura | `{"decisiones": [{"id", "fecha", "titulo", "decision", "motivo", "descartado", "estado", "confianza", "sustituye", "sustituida_por", "procedencia", "confirmacion"}]}`; `estado` es `vigente`, `sustituida` o `cuarentena` |
| `GET /v1/cuarentena` | lectura | Bandeja: `{"decisiones": [...], "notas": [{"ruta", "etag", "actualizado"}]}` |
| `POST /v1/confirmar` | confirmar | `{"id": "dec-..."}` o `{"ruta": "notas/x.md"}`: lo saca de la cuarentena y anota quién confirma. Con `escritura`, 403 |
| `GET /v1/exportar` | lectura | Paquete `tar.gz` de la nube con todo el espacio y el `ETag` de su revisión |
| `POST /v1/importar` | escritura | Sustituye el espacio por un paquete verificado (manifiesto y hashes). **Exige `If-Match`**. Si el paquete cambia archivos de control, solo `admin`; con `escritura`, lo importado entra en cuarentena |
| `POST /mcp` | lectura o escritura | MCP sin estado: 2026-07-28 y 2025-11-25 |

Credencial: `Authorization: Bearer cz_...` (o un JWT). Si llega `Origin` y no está en `CERTEZA_SERVER_ORIGENES`, 403.

Todas las rutas usan la misma credencial y el mismo control de `Origin`; el espacio sale siempre de la credencial.
`certeza-app` en modo equipo usa estas rutas para enseñar el árbol de notas, las decisiones y la bandeja de cuarentena.

### Permisos

Cada clave tiene un permiso, de menos a más. Cada uno incluye lo del anterior:

| Permiso | Para quién | Qué puede hacer |
|---|---|---|
| `lectura` | Agentes y personas que consultan | `ask`, `expand`, leer notas, decisiones, cuarentena y exportar |
| `escritura` | Agentes | Escribir notas, `decide` e importar. Todo lo que escribe entra en cuarentena y nunca toca los archivos de control |
| `confirmar` | La persona que revisa | Lo anterior y `POST /v1/confirmar`. Lo que escribe no entra en cuarentena. No puede confirmar una decisión escrita con su misma identidad |
| `admin` | Quien administra el espacio | Todo, también confirmar lo propio e importar paquetes que cambian `decisiones.jsonl`, `firmas.jsonl` o `.mem-config.json` |

`confirmar` está separado de `escritura` a propósito: una clave de agente nunca puede sacar de la cuarentena lo que
ella misma u otro agente escribió. Crea las claves con `clave crear --permiso lectura|escritura|confirmar|admin`.
Con JWT, el permiso es el mayor de los scopes `certeza:lectura`, `certeza:escritura`, `certeza:confirmar` y
`certeza:admin` que traiga el token.

### Revisiones: `ETag`, `If-Match` y 412

- El `ETag` de un archivo es `"sha256:<hex>"` de sus bytes. El del espacio (en `exportar` e `importar`) es
  `"sha256:<hex>"` del manifiesto (ruta -> sha256), el mismo hash que usa el paquete de la nube.
- `If-Match` admite uno o varios ETags (se ignora `W/`) o `*` (vale si el archivo existe). Si no coincide con lo
  que hay en el servidor, **412 `REVISION_CONFLICT`** y no se toca nada: hay que volver a leer y reintentar. La
  comprobación va dentro de la misma transacción que la escritura, así que dos editores a la vez nunca se pisan.
- En `PUT` y `DELETE` de notas `If-Match` es opcional (los clientes antiguos siguen funcionando). En
  `POST /v1/importar` es obligatorio: sin él, **428 `PRECONDITION_REQUIRED`**. `If-Match: *` fuerza la sustitución.

### Importar sin perder nada

Antes de importar se guarda una copia de la base del espacio en `tenants/<uuid>/anterior-importacion.bak` (una sola
generación; fuera del patrón `*.sqlite`, Litestream no la replica). Si algo falla a mitad, la transacción se deshace;
si falla después de confirmarla (el resultado no coincide con el paquete o `PRAGMA quick_check` no da `ok`), el
espacio vuelve a esa copia. En los dos casos queda exactamente como estaba: mismas fuentes, misma revisión y mismas
respuestas.

### Registro de accesos (auditoría)

Cada petición autenticada deja una línea en `tenants/<uuid>/accesos.jsonl`: hora UTC, operación (`ask`,
`poner_nota`, `mcp:decide`...), canal (`rest` o `mcp`), identidad autenticada (`clave:<id>` o `jwt:<sub>`), cliente
MCP autodeclarado (marcado como no fiable), resultado (`ok` o un código), milisegundos y la **huella SHA-256** de los
argumentos. **Nunca el texto de una consulta, de una ruta ni de una nota** (lo comprueba una prueba con texto
canario). Al pasar de 8 MiB rota a `accesos.1.jsonl`. Las credenciales rechazadas no se apuntan: no hay espacio.

### Cuarentena y procedencia

Lo que escribe un agente por el servidor entra en cuarentena, igual que por el MCP local:

- `decide` por `/mcp` guarda `procedencia: {canal: "mcp", autor: <identidad autenticada>, agente: <clientInfo de
  la petición o, si no lo trae, la identidad>}` y `confianza: "cuarentena"`.
- `POST /v1/decide` guarda `canal: "servidor"`, el mismo `autor` y como `agente` el campo opcional `agente` (o la
  identidad), también en cuarentena.
- `ask` las enseña con la marca `[CUARENTENA]` y nunca como respuesta firme. `POST /v1/confirmar`, con una clave `confirmar` o
  `admin`, las saca de la cuarentena: en decisiones añade una línea con `confianza: verificada` y `confirmacion: {por, fecha}` (nunca borra
  nada); en notas cambia `confianza:` y anota `confirmada_por:`. `por` es siempre la identidad autenticada.

**MCP**: herramientas `ask`, `expand` y, con permiso de escritura, `decide`; mismos esquemas y formato que el MCP
local. En 2026-07-28 se exigen `MCP-Protocol-Version`, `Mcp-Method` y, en `tools/call`, `Mcp-Name`, y deben coincidir
con el cuerpo (si no, 400 con `-32020`). En 2025-11-25 `initialize` se contesta sin crear sesión. Nunca se emite
`Mcp-Session-Id`. `GET` y `DELETE` en `/mcp` dan 405.

## Backend `servidor` de `certeza nube`

`nube.json` con `{"backend": "servidor", "url": "https://memoria.ejemplo.org", "clave": "cz_..."}` crea un
`ServidorBackend` (usa `httpx`, como `gdrive`; el paquete base sigue sin dependencias). Como el servidor no cifra de
extremo a extremo, **solo se acepta con `privacidad: equipo`**: en `privado` y en `air-gapped` falla cerrado con
`ErrorPoliticaRed` antes de abrir ninguna conexión (`motor/politica.py`). Exige `https://` salvo en el propio equipo.

No guarda los paquetes cifrados por revisión de los demás backends: `exportar()` devuelve `(paquete, etag)` e
`importar(paquete, etag)` sube con `If-Match` y devuelve el ETag nuevo; si el espacio cambió, `ConflictoRevision`
(412) y no se sobrescribe nada. Los métodos de paquetes cifrados (`list_project`, `get`, `put_new`...) fallan con un
error claro.

El paquete exportado lo lee `nube/paquete.py`. Si el espacio tiene `AGENTS.md` o documentos `.docx`, `certeza nube`
no los admite (su política solo sube datos de texto de `memoria/`): impórtalos en otro servidor o cópialos a mano.

## Arrancar en local

```bash
pip install ./ ./servidor            # desde la raíz del repositorio; ./servidor[jwt] para JWT
certeza-server --datos ./datos espacio crear --nombre "Equipo"            # imprime el id del espacio
certeza-server --datos ./datos clave crear --espacio <id> --permiso escritura --archivo clave.txt
certeza-server --datos ./datos clave crear --espacio <id> --permiso confirmar --archivo revisor.txt   # la persona que confirma
certeza-server --datos ./datos servir --host 127.0.0.1 --puerto 8080
curl -s http://127.0.0.1:8080/v1/ask -H "Authorization: Bearer $(cat clave.txt)" -d '{"q": "proveedor de fibra"}'
```

Sin modelos funciona en capa léxica. Para la capa semántica: `pip install ./[semantic]` y `certeza instalar-semantico`.

## Modo equipo en el navegador

Compila la interfaz y configura `CERTEZA_SERVER_UI_DIR` con la ruta a `app/ui/dist`. Incluye en
`CERTEZA_SERVER_ORIGENES` el origen exacto que verán los usuarios (esquema, host y puerto si procede).
Desde la raíz del repositorio, para probarlo en local:

```bash
npm --prefix app/ui ci
npm --prefix app/ui run build
export CERTEZA_SERVER_UI_DIR="$PWD/app/ui/dist"
export CERTEZA_SERVER_ORIGENES="http://127.0.0.1:8080"
certeza-server --datos ./datos servir --host 127.0.0.1 --puerto 8080
```

En Windows PowerShell, usa `$env:CERTEZA_SERVER_UI_DIR = "$PWD/app/ui/dist"` y
`$env:CERTEZA_SERVER_ORIGENES = "http://127.0.0.1:8080"` en lugar de `export`. Desde Python también puedes
pasar `ui_dir` a `crear_app()`. Si el directorio falta, `/app` devuelve 404 y la API sigue disponible.

Abre `http://127.0.0.1:8080/app/`, pulsa **Conectar a equipo** y copia el token del espacio que quieres abrir.
La URL inicial es el propio origen. La política de seguridad de la interfaz servida en `/app` limita las conexiones
a ese origen. Usa HTTPS en la URL pública cuando el servidor esté en otra máquina.

La API recibe el token en la cabecera `Authorization: Bearer`. El navegador lo mantiene en memoria durante la sesión.
**Desconectar** cancela las peticiones del cliente, borra la credencial y vuelve a la demostración. Al recargar hay que
introducir el token de nuevo.

## Docker (un contenedor)

```bash
docker build -f servidor/Dockerfile -t certeza-server .
docker volume create certeza-datos && docker volume create certeza-modelos
docker run --rm -v certeza-modelos:/home/certeza/.cache/certeza/models certeza-server certeza instalar-semantico
docker run --rm -v certeza-datos:/datos certeza-server certeza-server espacio crear --nombre "Equipo"
docker run --rm -v certeza-datos:/datos certeza-server certeza-server clave crear --espacio <id> --permiso escritura
docker run -d --name certeza -p 127.0.0.1:8080:8080 \
  -v certeza-datos:/datos -v certeza-modelos:/home/certeza/.cache/certeza/models certeza-server
```

Pon delante un proxy con TLS (Caddy, Traefik o nginx) y dile al servidor cuál es con `--proxies IP,CIDR` o
`CERTEZA_SERVER_PROXIES_CONFIABLES` (IPs o redes CIDR separadas por comas). Solo si la conexión llega de uno de
ellos se cree `X-Forwarded-For`, y de esa cabecera vale la entrada más a la derecha que no sea otro proxy de
confianza: un cliente no puede inventarse la IP. Esa IP real es la que cuenta para frenar los fallos de
credencial, por pareja de IP y clave, y una clave válida nunca espera por los fallos de otros. Sin `--proxies`, la
cabecera se ignora y todos los clientes que entren por el proxy comparten su IP. Variables: `CERTEZA_SERVER_PROCESOS` (por defecto la mitad de
los núcleos, como mucho 4), `CERTEZA_SERVER_ORIGENES`, `CERTEZA_SERVER_URL` y, para JWT,
`CERTEZA_SERVER_JWT_EMISOR`, `CERTEZA_SERVER_JWT_AUDIENCIA`, `CERTEZA_SERVER_JWT_JWKS` (o `CERTEZA_SERVER_JWT_CLAVE`),
`CERTEZA_SERVER_JWT_ALGORITMOS` y `CERTEZA_SERVER_JWT_CLAIM` (por defecto `certeza_espacio`; el permiso sale de los
scopes `certeza:lectura`, `certeza:escritura`, `certeza:confirmar` y `certeza:admin`).

Para habilitar el modo equipo en Docker, añade al comando `docker run` el volumen de solo lectura
`-v "$PWD/app/ui/dist:/ui:ro"`, la variable `-e CERTEZA_SERVER_UI_DIR=/ui` y el origen público en
`CERTEZA_SERVER_ORIGENES`.

### Copias con Litestream (opcional)

Litestream 0.5 replica una carpeta entera de bases y descubre las nuevas con `watch: true`. Como proceso acompañante
con el volumen de datos montado:

```yaml
dbs:
  - dir: /datos/tenants
    pattern: "*.sqlite"
    recursive: true
    watch: true
    replica:
      url: s3://tu-bucket/certeza/tenants
  - path: /datos/control.sqlite
    replica:
      url: s3://tu-bucket/certeza/control
```

Cifra el bucket (o usa uno tuyo con cifrado del lado del servidor). Que Litestream aguante miles de bases solo lo
afirman sus autores: pruébalo con tu volumen antes de depender de ello.

## Límites conocidos (fase 1)

- Un solo contenedor: cuotas en memoria y disco local (nunca NFS ni EFS: SQLite y sus candados no son fiables en red).
- Por espacio: 2.000 archivos, 64 MiB en total, 5 MiB por texto y 20 MiB por `.docx`, como el MCP local.
- El servidor usa funciones internas del motor: fija `certeza==` exacta y lleva pruebas de contrato en
  `servidor/tests/test_contrato_duro.py`. Desde L51 usa además `resolve_decisions` y `procedencia_confianza`
  (lectura de decisiones y de la cuarentena) y pasa `procedencia` y `confianza` por nombre a `construir_decision`.
- En un empate de puntuación el motor desempata por orden de inserción; el servidor indexa en el mismo orden que el
  indexado local para dar las mismas respuestas. Tras muchas ediciones, el orden puede divergir del de una copia local
  reconstruida desde cero (igual que pasa entre dos copias locales con historiales distintos).
