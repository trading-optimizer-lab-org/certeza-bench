# Destinos de la nube cifrada: GitHub, S3/R2, Google Drive, carpeta sincronizada y espejos

certeza cifra cada paquete en tu equipo (AES-256-GCM) antes de que salga. El destino solo guarda blobs
`.mem.enc` que nadie puede leer sin tu clave E2EE de `~/.certeza/nube.json`. Esta guía explica cómo
configurar cada destino y cómo tener varios a la vez.

Todo se configura con `python certeza.py nube configurar --tipo <tipo> ...`. La clave E2EE se genera sola
la primera vez. Guarda una copia segura de `nube.json`: sin esa clave la copia en la nube es ilegible.

## GitHub Releases (por defecto)

```bash
gh auth login
python certeza.py nube configurar --tipo github --repo tu-usuario/certeza-vault
```

- El repositorio debe ser **privado**: certeza lo comprueba antes de cada subida y, si no lo es, no sube nada.
- El token nunca se guarda en disco: sale de `GITHUB_TOKEN`, `GH_TOKEN` o `gh auth token`.

## S3 o Cloudflare R2

```bash
python certeza.py nube configurar --tipo s3 --endpoint https://<cuenta>.r2.cloudflarestorage.com --bucket certeza-vault --credenciales-s3
```

- `--credenciales-s3` pide la clave de acceso y la secreta sin mostrarlas.
- En R2 la comprobación de privacidad solo ve la API S3: revisa en el panel de Cloudflare que el acceso
  público del bucket (r2.dev o dominio propio) está desactivado.

## Google Drive por su API (`gdrive`)

Usa la API REST v3 con `httpx`, sin librerías de Google.

1. En Google Cloud Console crea un proyecto, activa **Google Drive API** y crea un **ID de cliente OAuth**
   de tipo **Aplicación de escritorio**. Si la pantalla de consentimiento está en modo de prueba, añade tu
   cuenta como usuario de prueba.
2. Da el permiso:

```bash
python certeza.py nube configurar --tipo gdrive --client-id <id>.apps.googleusercontent.com --credenciales-gdrive
```

- Se abre el navegador con la página de permiso de Google. La respuesta vuelve a un servidor temporal en
  `127.0.0.1` y el flujo usa PKCE.
- Sin navegador, o en un equipo remoto, añade `--sin-navegador`: abre la dirección en cualquier equipo y,
  cuando Google te lleve a `http://127.0.0.1:...` (la página no cargará), copia esa dirección entera y
  pégala en la consola.
- `--credenciales-gdrive` pide el *client secret* sin mostrarlo. Para clientes de escritorio Google lo pide
  en el canje, pero no lo trata como secreto. Si tu cliente no lo tiene, pulsa Enter.
- Se guardan `client_id`, `refresh_token` y, si lo hay, `client_secret` en `nube.json`, con permisos
  privados. Nunca se imprime ningún token. Si Google entrega un `refresh_token` nuevo, certeza lo
  guarda solo.

Dónde se guardan los datos:

| Modo | Opción | Permiso pedido | Qué ves en tu Drive |
| --- | --- | --- | --- |
| Carpeta oculta de la aplicación (por defecto) | `--drive-modo appDataFolder` | `drive.appdata` | Nada: no ocupa tu árbol de carpetas y no se puede compartir |
| Carpeta visible | `--drive-carpeta certeza-vault` o `--drive-carpeta-id <id>` | `drive.file` | Una carpeta `certeza-vault` con `certeza-proy-<id>` y `certeza-modelos` |

- En modo carpeta visible, certeza solo ve lo que ha creado él mismo. `--drive-carpeta-id` sirve para una
  carpeta creada por certeza en otro equipo con el mismo ID de cliente.
- Si la carpeta visible o una de sus subcarpetas se comparte con «cualquiera con el enlace», certeza la da
  por pública y no sube nada. Si se comparte con tu dominio, la trata como interna y tampoco sube. Un
  archivo compartido de uno en uno no se detecta: no compartas nada dentro de esa carpeta.
- Drive permite dos archivos con el mismo nombre. Para que una subida nunca pise a otra, certeza mira
  antes si el nombre existe y, tras subir, vuelve a listar. Si otro equipo subió el mismo nombre a la vez,
  gana el más antiguo y el otro retira su copia.

## Carpeta local sincronizada (`carpeta`)

Sirve para Google Drive para escritorio, OneDrive, Dropbox, iCloud, un NAS o un USB.

```bash
python certeza.py nube configurar --tipo carpeta --ruta "C:\Users\tu-usuario\Google Drive\certeza-vault"
```

- Estructura: `<ruta>/proyectos/<id>/<revision>.mem.enc` y `<ruta>/modelos/<carpeta>/<archivo>`.
- La escritura es atómica y nunca sobrescribe. Si el sistema de archivos no admite enlaces duros
  (exFAT o unidades virtuales), usa una alternativa que tampoco sobrescribe.
- Se rechazan nombres con `..`, separadores, `:` o nombres reservados de Windows, y cualquier enlace o
  junction dentro de la carpeta. Los archivos «solo en la nube» de OneDrive o Drive se aceptan.
- Si la carpeta no está disponible (unidad desconectada), la sincronización queda pendiente como si no
  hubiera red.
- La privacidad depende de la carpeta. certeza no puede saber si la compartes, así que no la compartas.
  Aun compartida, solo contiene datos cifrados.
- Las copias de conflicto del programa de sincronización (`r-... (1).mem.enc`) se ignoran.

## Espejos simultáneos

Tienes un destino principal y uno o varios espejos. Por ejemplo, principal GitHub con espejos Google
Drive y un USB, o principal Google Drive con espejo GitHub.

```bash
python certeza.py nube espejo añadir --tipo gdrive --client-id <id> --nombre drive
python certeza.py nube espejo añadir --tipo carpeta --ruta "D:\certeza-vault" --nombre usb
python certeza.py nube espejo listar
python certeza.py nube espejo sincronizar --todos
python certeza.py nube espejo quitar usb
```

- **Un solo cifrado.** El paquete se cifra una vez y el mismo blob va a todos los destinos.
- **Subidas y borrados.** Primero se hacen en el principal; si falla, falla la operación. Luego en cada
  espejo; si un espejo falla, por ejemplo sin conexión, la subida sigue siendo correcta y verás un
  `[AVISO SYNC]` que lo dice.
- **Lecturas.** Se leen del principal. Si no responde, se leen del primer espejo que conteste, y te avisa.
- **Puesta al día.** En la primera subida de cada proceso, a un espejo sano se le copia lo que le falte del
  principal, hasta 50 objetos. `nube espejo sincronizar` hace la unión completa en todas las direcciones,
  sin volver a cifrar ni sobrescribir. Una revisión antigua que vuelva al principal la retira la rotación
  en la siguiente subida.
- **Privacidad.** Antes de subir se comprueban todos los destinos. Si un espejo es público o interno, no se
  sube nada a ningún sitio. Un espejo que no se puede comprobar se queda fuera de esa subida, con aviso,
  y no entra en la caché de privacidad.
- **Credenciales.** Los espejos GitHub usan el mismo token de entorno o de `gh`. Los espejos S3 y Google
  Drive guardan las suyas en `nube.json`. `espejo listar` y `nube estado` nunca muestran tokens ni claves.
- Un espejo mal configurado, por ejemplo sin token de GitHub en ese equipo, se omite con aviso y no frena
  al principal.

## Cambiar de destino principal sin perder historial

1. Añade el nuevo destino como espejo: `nube espejo añadir --tipo gdrive ...`.
2. Cópialo todo: `nube espejo sincronizar --todos`.
3. Configúralo como principal (`nube configurar --tipo gdrive ...`) y, si quieres, deja el anterior como
   espejo.

Un `nube.json` antiguo, con un solo destino `github` o `s3`, sigue funcionando igual: no hay que migrar
nada. En `nube.json` también se acepta `"tipo"` como sinónimo de `"backend"`.

## Ejemplo de `nube.json`

```json
{
  "backend": "github",
  "repo": "tu-usuario/certeza-vault",
  "key": "<clave E2EE generada por certeza>",
  "espejos": [
    {"backend": "carpeta", "ruta": "D:\\certeza-vault", "nombre": "usb"},
    {"backend": "gdrive", "client_id": "<id>.apps.googleusercontent.com", "refresh_token": "<lo guarda certeza>",
     "root_mode": "appDataFolder", "nombre": "drive"}
  ]
}
```
