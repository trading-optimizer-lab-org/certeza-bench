# certeza-sdk

Cliente TypeScript para `certeza-server`, la versión de certeza para varios usuarios. No tiene dependencias en tiempo de ejecución: usa `fetch`, que ya viene en Node 18 o posterior y en los navegadores.

El paquete es privado: no está publicado en npm. Consulta el apartado "Publicación" antes de cambiarlo.

## Requisitos

- Node.js 18 o posterior.
- Un `certeza-server` en marcha. Cómo montarlo está en `docs/certeza-server.md`.

## Uso

```ts
import { AccesoDenegadoError, CertezaCliente, ConflictoVersionError } from "certeza-sdk";

const cliente = new CertezaCliente({
  url: "https://memoria.ejemplo.org",
  clave: process.env.CERTEZA_CLAVE!,
});

// Preguntar a la memoria.
const respuesta = await cliente.ask("proveedor de fibra");
console.log(respuesta.estado, respuesta.banda, respuesta.texto);

// Editar una nota sin pisar cambios ajenos.
const actual = await cliente.leerNota("notas/cliente.md");
const texto = new TextDecoder().decode(actual.datos) + "\nNueva línea.\n";
try {
  await cliente.guardarNota("notas/cliente.md", texto, { ifMatch: actual.etag });
} catch (error) {
  if (error instanceof ConflictoVersionError) {
    // Alguien cambió la nota después de leerla: vuelve a leerla y reintenta.
  } else if (error instanceof AccesoDenegadoError) {
    // La clave es de solo lectura o no es válida.
  } else {
    throw error;
  }
}

// Registrar una decisión. Entra en cuarentena hasta que una persona la confirme.
const nueva = await cliente.decide({
  titulo: "Plazo de pago",
  decision: "El plazo de pago con el proveedor es de 30 días.",
});
console.log(nueva.confianza); // "cuarentena"

// Confirmar es de la persona que revisa: necesita su propia clave `confirmar` (o `admin`).
// Con la clave de escritura de un agente, el servidor responde 403.
const revisor = new CertezaCliente({ url: "https://memoria.ejemplo.org", clave: process.env.CERTEZA_CLAVE_REVISOR! });
await revisor.confirmar({ id: nueva.id });
```

El servidor no tiene una ruta de búsqueda aparte. La búsqueda es `ask`.

## Métodos

Los campos de las decisiones usan los nombres de la API, como `responde_a` o `sustituida_por`.

| Método | Ruta del servidor | Permiso |
|---|---|---|
| `salud()` | `GET /salud` | ninguno |
| `ask(q, { alt })` | `POST /v1/ask` | lectura |
| `expand(id, q?)` | `POST /v1/expand` | lectura |
| `decide(decision)` | `POST /v1/decide` | escritura |
| `listarNotas()` | `GET /v1/notas` | lectura |
| `leerNota(ruta)` | `GET /v1/notas/{ruta}` | lectura |
| `guardarNota(ruta, contenido, { ifMatch })` | `PUT /v1/notas/{ruta}` | escritura |
| `borrarNota(ruta, { ifMatch })` | `DELETE /v1/notas/{ruta}` | escritura |
| `decisiones()` | `GET /v1/decisiones` | lectura |
| `cuarentena()` | `GET /v1/cuarentena` | lectura |
| `confirmar({ id })` o `confirmar({ ruta })` | `POST /v1/confirmar` | confirmar |
| `exportar()` | `GET /v1/exportar` | lectura |
| `importar(datos, { ifMatch })` | `POST /v1/importar` | escritura |

Los permisos van de menos a más: `lectura`, `escritura`, `confirmar` y `admin`. Lo que guarda una clave de `escritura` entra en cuarentena: una nota sin cabecera se lee con `confianza: cuarentena` delante. Solo `confirmar` o `admin` la sacan, y una clave `confirmar` no puede confirmar una decisión escrita con su misma identidad. Un paquete que cambie `decisiones.jsonl`, `firmas.jsonl` o `.mem-config.json` solo lo importa `admin`.

`ifMatch` es el ETag que leíste antes. Si no coincide con el del servidor, la escritura se cancela y no cambia nada. Para `importar` es obligatorio, porque sustituye todo el espacio. Puedes pasar `"*"` en las notas para exigir solo que el archivo exista.

## Errores

- `CertezaError`: error base. Tiene `status` y `codigo`, que son los que devuelve el servidor, por ejemplo `NOT_FOUND`.
- `ConflictoVersionError`: el servidor responde 412. Hay que releer y reintentar.
- `AccesoDenegadoError`: 401 si la clave no es válida, 403 si no tiene permiso para esa acción.
- `status` 0 con `codigo` `TIMEOUT`: el servidor no respondió en `tiempoMs`. Con `codigo` `RED`: no hubo conexión.

## Seguridad

- La clave da acceso a un espacio de memoria. No la pongas en código que se sirva a un navegador público.
- Sirve el servidor detrás de HTTPS.
- Usa claves de solo lectura cuando una herramienta solo consulte.

## Pruebas

Las pruebas arrancan un `certeza-server` real en una carpeta temporal. Cada ejecución crea su propio espacio, así que no tocan tu memoria.

Desde la raíz del repositorio, instala el servidor y después prueba el SDK:

```
python -m pip install ./ ./servidor
cd integraciones/sdk-ts
npm ci
npm run typecheck
npm run build
npm test
```

Si el comando de Python no se llama `python`, define la variable `CERTEZA_SDK_PYTHON` con la ruta del ejecutable.

## Publicación

El paquete no se publica en npm. Tiene `"private": true` en `package.json` para evitar una publicación por error. Antes de publicarlo hay que quitar esa marca y cambiar `OWNER` en el campo `repository`. Esa decisión es del dueño del proyecto.
