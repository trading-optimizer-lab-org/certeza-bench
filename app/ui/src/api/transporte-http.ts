import { ErrorApp, METODOS, campoTexto, type Metodo, type SistemaInfoResult, type Transporte } from "./tipos";

type Parametros = Record<string, unknown>;
type Fetch = (url: string, init: RequestInit) => Promise<Response>;
type Enviar = (camino: string, init?: RequestInit) => Promise<Response>;
type Ruta = (enviar: Enviar, parametros: Parametros) => Promise<unknown>;

async function json(res: Response): Promise<unknown> {
  return res.json();
}

function objeto(valor: unknown): valor is Parametros {
  return typeof valor === "object" && valor !== null && !Array.isArray(valor);
}

function etag(valor: unknown): string {
  const normalizado = typeof valor === "string" ? valor.replace(/^"(.*)"$/, "$1") : "";
  if (!/^sha256:[0-9a-f]{64}$/.test(normalizado)) {
    throw new ErrorApp("ERROR", "El servidor no devolvió un ETag válido.");
  }
  return normalizado;
}

function normalizarEtags(valor: unknown) {
  if (!objeto(valor)) return valor;
  if (Array.isArray(valor.notas)) {
    return {
      ...valor,
      notas: valor.notas.map((nota: unknown) => objeto(nota) ? { ...nota, etag: etag(nota.etag) } : nota),
    };
  }
  return "etag" in valor ? { ...valor, etag: etag(valor.etag) } : valor;
}

function caminoNota(p: Parametros) {
  const ruta = campoTexto(p, "ruta");
  if (!ruta || ruta.includes("\\") || ruta.split("/").some((parte) => !parte || parte === "." || parte === "..")) {
    throw new ErrorApp("PARAMETRO_INVALIDO", "La ruta debe ser relativa a memoria/.");
  }
  return "/v1/notas/" + ruta.split("/").map(encodeURIComponent).join("/");
}

const get = (camino: string): Ruta => async (enviar) => normalizarEtags(await json(await enviar(camino)));
const post = (camino: string, cuerpo = (p: Parametros): Parametros => p): Ruta => async (enviar, p) =>
  normalizarEtags(await json(await enviar(camino, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(cuerpo(p)),
  })));

const ponerNota = (creando: boolean): Ruta => async (enviar, p) => {
  const camino = caminoNota(p);
  const base = campoTexto(p, "etag_base");
  const contenido = campoTexto(p, "contenido");
  if (contenido === undefined || (!creando && base === undefined)) {
    throw new ErrorApp("PARAMETRO_INVALIDO", "Guardar requiere contenido y un ETag para la revisión.");
  }
  if (creando) {
    // El servidor actual no admite If-None-Match. Comprobamos la existencia antes del PUT.
    const previa = await enviar(camino, { method: "HEAD" });
    if (previa.ok) throw new ErrorApp("YA_EXISTE", "La nota ya existe.");
  }
  const headers = new Headers({ "Content-Type": "text/plain; charset=utf-8" });
  if (!creando) headers.set("If-Match", `"${etag(base)}"`);
  const res = await enviar(camino, { method: "PUT", headers, body: contenido });
  const valor = await json(res);
  return {
    ruta: p.ruta,
    etag: etag(res.headers.get("ETag") ?? (objeto(valor) ? valor.etag : undefined)),
  };
};

const RUTAS: Record<Metodo, Ruta | null> = {
  "sistema.info": async (enviar): Promise<SistemaInfoResult> => {
    const salud = await json(await enviar("/salud"));
    return {
      version: (objeto(salud) && campoTexto(salud, "version")) || "",
      python_version: "",
      privacidad: { modo: "equipo", origen: "servidor" },
      proyecto: { nombre: "", carpeta: "" },
      metodos_disponibles: METODOS.filter((m) => RUTAS[m] !== null),
    };
  },
  "sistema.ping": async (enviar) => ({ ok: (await enviar("/salud")).ok }),
  "notas.listar": get("/v1/notas"),
  "notas.leer": async (enviar, p) => {
    const res = await enviar(caminoNota(p));
    let contenido: string;
    try {
      contenido = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(await res.arrayBuffer());
    } catch {
      throw new ErrorApp("NO_ES_TEXTO", "La nota no es texto UTF-8.");
    }
    return { ruta: p.ruta, contenido, etag: etag(res.headers.get("ETag")) };
  },
  "notas.escribir": ponerNota(false),
  "notas.crear": ponerNota(true),
  "buscar.ask": post("/v1/ask", ({ q, alt }) => ({ q, alt })),
  "buscar.search": null,
  "buscar.expand": post("/v1/expand"),
  "decisiones.listar": get("/v1/decisiones"),
  "decisiones.decidir": post("/v1/decide"),
  "decisiones.sustituir": post("/v1/decide"),
  "bandeja.listar": get("/v1/cuarentena"),
  "bandeja.aprobar": post("/v1/confirmar"),
  "bandeja.rechazar": null,
  "ingesta.analizar": null,
  "ingesta.preparar": null,
  "ingesta.aplicar": null,
  "ingesta.deshacer": null,
  "privacidad.estado": null,
  "privacidad.fijar": null,
  "accesos.listar": null,
  "informe.aepd": null,
  "conectar.detectar": null,
  "conectar.aplicar": null,
  "conectar.restaurar": null,
  "salud.resumen": null,
  "examen.ejecutar": null,
  "cliente.borrar": null,
};

const CODIGOS: Record<number, string> = {
  400: "PARAMETRO_INVALIDO",
  401: "NO_AUTORIZADO",
  403: "PROHIBIDO",
  404: "NO_EXISTE",
  409: "CONFLICTO",
  412: "CONFLICTO",
};

const MENSAJES: Record<number, string> = {
  401: "El servidor no acepta esta clave. Comprueba el token Bearer e inténtalo de nuevo.",
  403: "El servidor ha rechazado los permisos de la clave o el origen de esta página.",
  412: "El contenido ha cambiado en el servidor. Vuelve a abrirlo antes de guardar.",
};

export interface OpcionesHttp {
  base: string;
  token: string;
  signal?: AbortSignal;
  fetch?: Fetch;
}

export function crearTransporteHttp({ base, token, signal, fetch: enviar = fetch }: OpcionesHttp): Transporte {
  let url: URL;
  try {
    url = new URL(base);
  } catch {
    throw new ErrorApp("PARAMETRO_INVALIDO", "Introduce una URL de servidor válida (HTTP o HTTPS).");
  }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
    throw new ErrorApp("PARAMETRO_INVALIDO", "Introduce una URL HTTP o HTTPS sin credenciales, consulta ni fragmento.");
  }
  const servidor = url.origin + url.pathname.replace(/\/+$/, "");
  signal?.addEventListener("abort", () => { token = ""; }, { once: true });

  return {
    nombre: "http",
    async rpc(metodo, parametros = {}) {
      const ruta = RUTAS[metodo];
      if (!ruta) throw new ErrorApp("NO_DISPONIBLE", `El servidor aún no ofrece ${metodo}.`);
      if (metodo === "buscar.ask" && parametros.a_fecha !== undefined) {
        throw new ErrorApp("NO_DISPONIBLE", "El servidor aún no admite preguntas a fecha.");
      }
      return ruta(async (camino, init = {}) => {
        signal?.throwIfAborted();
        const headers = new Headers(init.headers);
        headers.set("Authorization", `Bearer ${token}`);
        const res = await enviar(servidor + camino, {
          ...init, credentials: "omit", redirect: "error", headers, signal,
        });
        if (!res.ok && !(init.method === "HEAD" && res.status === 404)) {
          throw new ErrorApp(CODIGOS[res.status] ?? "ERROR",
            MENSAJES[res.status] ?? `El servidor respondió ${res.status}.`);
        }
        return res;
      }, parametros);
    },
  };
}
