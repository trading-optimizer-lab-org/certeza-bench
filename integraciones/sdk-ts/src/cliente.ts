import { AccesoDenegadoError, CertezaError, ConflictoVersionError } from "./errores.js";
import type {
  Cuarentena,
  Decision,
  NotaInfo,
  NuevaDecision,
  ResultadoConfirmar,
  ResultadoDecide,
  RespuestaAsk,
  Salud,
} from "./tipos.js";

/** Opciones para crear el cliente. */
export interface OpcionesCliente {
  /** Dirección del servidor, por ejemplo "https://memoria.ejemplo.org". */
  url: string;
  /** Clave de API "cz_...", con permiso de lectura, escritura, confirmar o admin. */
  clave: string;
  /** Tiempo máximo por petición, en milisegundos. Por defecto, 30.000. */
  tiempoMs?: number;
}

/** Control de versión para escribir. Pasa el ETag que leíste antes, o "*" si solo quieres exigir que exista. */
export interface OpcionesRevision {
  ifMatch?: string;
}

const TIEMPO_POR_DEFECTO = 30_000;
// El servidor da hasta 300 segundos a una importación completa.
const TIEMPO_IMPORTAR = 300_000;

interface Opciones {
  json?: unknown;
  cuerpo?: string | Uint8Array;
  tipo?: string;
  ifMatch?: string;
  tiempoMs?: number;
}

/** Cliente de certeza-server. Usa fetch nativo: no tiene dependencias en tiempo de ejecución. */
export class CertezaCliente {
  private readonly base: string;
  private readonly clave: string;
  private readonly tiempoMs: number;

  constructor(opciones: OpcionesCliente) {
    this.base = opciones.url.replace(/\/+$/, "");
    this.clave = opciones.clave;
    this.tiempoMs = opciones.tiempoMs ?? TIEMPO_POR_DEFECTO;
  }

  /** Estado del servidor. No necesita clave válida. */
  async salud(): Promise<Salud> {
    return leerJson<Salud>(await this.pedir("GET", "/salud"));
  }

  /** Busca en la memoria. `alt` son reformulaciones de la pregunta. */
  async ask(q: string, opciones: { alt?: string[] } = {}): Promise<RespuestaAsk> {
    return leerJson<RespuestaAsk>(await this.pedir("POST", "/v1/ask", { json: { q, ...opciones } }));
  }

  /** Amplía una respuesta a partir de su id. Devuelve el texto. */
  async expand(id: string, q?: string): Promise<string> {
    const cuerpo = await leerJson<{ texto: string }>(await this.pedir("POST", "/v1/expand", { json: { id, q } }));
    return cuerpo.texto;
  }

  /** Registra una decisión. Entra en cuarentena hasta que una persona la confirme. */
  async decide(decision: NuevaDecision): Promise<ResultadoDecide> {
    return leerJson<ResultadoDecide>(await this.pedir("POST", "/v1/decide", { json: decision }));
  }

  /** Lista los archivos de memoria/. */
  async listarNotas(): Promise<NotaInfo[]> {
    const cuerpo = await leerJson<{ notas: NotaInfo[] }>(await this.pedir("GET", "/v1/notas"));
    return cuerpo.notas;
  }

  /** Lee un archivo de memoria/ con su ETag. `datos` son los bytes; en notas de texto, decodifícalos en UTF-8. */
  async leerNota(ruta: string): Promise<{ datos: Uint8Array; etag: string; tipo: string }> {
    const res = await this.pedir("GET", rutaNota(ruta));
    return {
      datos: new Uint8Array(await res.arrayBuffer()),
      etag: etagDe(res),
      tipo: res.headers.get("content-type") ?? "application/octet-stream",
    };
  }

  /** Guarda un archivo de memoria/. Con `ifMatch`, falla con ConflictoVersionError si cambió en el servidor. */
  async guardarNota(
    ruta: string,
    contenido: string | Uint8Array,
    opciones: OpcionesRevision = {},
  ): Promise<{ etag: string; indexados: number }> {
    const res = await this.pedir("PUT", rutaNota(ruta), { cuerpo: contenido, ifMatch: opciones.ifMatch });
    const cuerpo = await leerJson<{ etag: string; indexados: number }>(res);
    return { etag: cuerpo.etag, indexados: cuerpo.indexados };
  }

  /** Borra un archivo de memoria/. Acepta `ifMatch` igual que guardarNota. */
  async borrarNota(ruta: string, opciones: OpcionesRevision = {}): Promise<void> {
    await this.pedir("DELETE", rutaNota(ruta), { ifMatch: opciones.ifMatch });
  }

  /** Lista las decisiones resueltas (vigentes, sustituidas y en cuarentena). */
  async decisiones(): Promise<Decision[]> {
    const cuerpo = await leerJson<{ decisiones: Decision[] }>(await this.pedir("GET", "/v1/decisiones"));
    return cuerpo.decisiones;
  }

  /** Lo que falta por confirmar: decisiones y notas en cuarentena. */
  async cuarentena(): Promise<Cuarentena> {
    return leerJson<Cuarentena>(await this.pedir("GET", "/v1/cuarentena"));
  }

  /** Saca de la cuarentena una decisión (por `id`) o una nota (por `ruta`). */
  async confirmar(referencia: { id: string } | { ruta: string }): Promise<ResultadoConfirmar> {
    return leerJson<ResultadoConfirmar>(await this.pedir("POST", "/v1/confirmar", { json: referencia }));
  }

  /** Descarga todo el espacio como paquete comprimido, con su ETag de revisión. */
  async exportar(): Promise<{ datos: Uint8Array; etag: string }> {
    const res = await this.pedir("GET", "/v1/exportar");
    return { datos: new Uint8Array(await res.arrayBuffer()), etag: etagDe(res) };
  }

  /**
   * Sustituye todo el espacio por un paquete de `exportar`. Exige `ifMatch` con el ETag actual del espacio:
   * si no coincide, lanza ConflictoVersionError y no toca nada.
   */
  async importar(datos: Uint8Array, opciones: { ifMatch: string }): Promise<{ archivos: number; etag: string }> {
    const res = await this.pedir("POST", "/v1/importar", {
      cuerpo: datos,
      tipo: "application/gzip",
      ifMatch: opciones.ifMatch,
      tiempoMs: TIEMPO_IMPORTAR,
    });
    const cuerpo = await leerJson<{ archivos: number; etag: string }>(res);
    return { archivos: cuerpo.archivos, etag: cuerpo.etag };
  }

  private async pedir(metodo: string, ruta: string, opciones: Opciones = {}): Promise<Response> {
    const cabeceras: Record<string, string> = { Authorization: `Bearer ${this.clave}` };
    let cuerpo = opciones.cuerpo;
    if (opciones.json !== undefined) {
      cuerpo = JSON.stringify(opciones.json);
      cabeceras["Content-Type"] = "application/json";
    }
    if (opciones.tipo !== undefined) cabeceras["Content-Type"] = opciones.tipo;
    if (opciones.ifMatch !== undefined) cabeceras["If-Match"] = opciones.ifMatch;

    let res: Response;
    try {
      res = await fetch(this.base + ruta, {
        method: metodo,
        headers: cabeceras,
        body: cuerpo,
        signal: AbortSignal.timeout(opciones.tiempoMs ?? this.tiempoMs),
      });
    } catch (error) {
      throw errorDeConexion(error);
    }
    if (!res.ok) throw await errorDeRespuesta(res);
    return res;
  }
}

function rutaNota(ruta: string): string {
  return "/v1/notas/" + ruta.split("/").map(encodeURIComponent).join("/");
}

function etagDe(res: Response): string {
  return res.headers.get("etag") ?? "";
}

async function leerJson<T>(res: Response): Promise<T> {
  return (await res.json()) as T;
}

function errorDeConexion(error: unknown): CertezaError {
  const nombre = error instanceof Error ? error.name : "";
  if (nombre === "TimeoutError" || nombre === "AbortError") {
    return new CertezaError(0, "TIMEOUT", "El servidor no respondió a tiempo.");
  }
  return new CertezaError(0, "RED", "No se pudo conectar con el servidor.");
}

async function errorDeRespuesta(res: Response): Promise<CertezaError> {
  let codigo = `HTTP_${res.status}`;
  let mensaje = res.statusText || `Error HTTP ${res.status}`;
  try {
    const cuerpo = (await res.json()) as { error?: unknown; mensaje?: unknown };
    if (typeof cuerpo.error === "string") codigo = cuerpo.error;
    if (typeof cuerpo.mensaje === "string") mensaje = cuerpo.mensaje;
  } catch {
    // La respuesta no es JSON (por ejemplo, una página de error de un proxy): se quedan los valores genéricos.
  }
  if (res.status === 412) return new ConflictoVersionError(mensaje);
  if (res.status === 401 || res.status === 403) return new AccesoDenegadoError(res.status, codigo, mensaje);
  return new CertezaError(res.status, codigo, mensaje);
}
