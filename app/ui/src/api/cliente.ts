import {
  ErrorApp,
  campoTexto,
  type ElementoBandeja,
  type ArgumentosRpc,
  type Metodo,
  type MetodosRpc,
  type NotasLeerParams,
  type NotasLeerResult,
  type NotasEscribirParams,
  type NotasCrearParams,
  type BandejaAprobarParams,
  type BandejaRechazarParams,
  type IngestaPrepararParams,
  type SistemaInfoResult,
  type Transporte,
} from "./tipos";

export function tituloDeRuta(ruta: string) {
  const nombre = (ruta.split("/").at(-1) ?? ruta).replace(/\.md$/i, "").replace(/[-_]+/g, " ");
  return nombre.charAt(0).toUpperCase() + nombre.slice(1);
}

export function crearCliente(transporte: Transporte) {
  // El transporte es el límite con JSON-RPC y adapta sus respuestas al contrato.
  const rpc = <M extends Metodo>(metodo: M, ...[parametros]: ArgumentosRpc<M>) =>
    transporte.rpc(metodo, parametros && { ...parametros }) as Promise<MetodosRpc[M]["result"]>;
  const metodo = <M extends Metodo>(nombre: M) =>
    (...args: ArgumentosRpc<M>) => rpc(nombre, ...args);

  let info: Promise<SistemaInfoResult> | undefined;
  const rutasBandeja = new Set<string>();
  function obtenerInfo() {
    info ??= rpc("sistema.info").catch((error: unknown) => {
      info = undefined;
      throw error;
    });
    return info;
  }

  // La firma con ruta de texto sigue siendo la que consume Notas de la fase 0.
  function leerNota(ruta: string): Promise<string>;
  function leerNota(parametros: NotasLeerParams): Promise<NotasLeerResult>;
  async function leerNota(ruta: string | NotasLeerParams) {
    if (typeof ruta === "string") return (await rpc("notas.leer", { ruta })).contenido;
    return rpc("notas.leer", ruta);
  }

  function escribirNota(p: NotasEscribirParams | string, contenido?: string, etag_base?: string) {
    if (typeof p !== "string") return rpc("notas.escribir", p);
    if (contenido === undefined || etag_base === undefined) {
      return Promise.reject(new ErrorApp("PARAMETRO_INVALIDO", "Guardar requiere contenido y ETag."));
    }
    return rpc("notas.escribir", { ruta: p, contenido, etag_base });
  }

  function crearNota(p: NotasCrearParams | string, contenido?: string) {
    if (typeof p !== "string") return rpc("notas.crear", p);
    if (contenido === undefined) return Promise.reject(new ErrorApp("PARAMETRO_INVALIDO", "Falta el contenido."));
    return rpc("notas.crear", { ruta: p, contenido });
  }

  function destino(id: string): BandejaAprobarParams {
    return rutasBandeja.has(id) || id.endsWith(".md") || id.includes("/") ? { ruta: id } : { id };
  }

  async function aprobar(p: BandejaAprobarParams | string, textoEditado?: string) {
    if (typeof p !== "string") return rpc("bandeja.aprobar", p);
    const referencia = destino(p);
    if (textoEditado !== undefined) {
      const { decisiones } = await rpc("bandeja.listar");
      const original = "id" in referencia
        ? decisiones.find((d) => d.id === referencia.id)?.decision : tituloDeRuta(referencia.ruta);
      if (textoEditado !== original) throw new ErrorApp("NO_DISPONIBLE", "Aprobar no admite editar el texto.");
    }
    return rpc("bandeja.aprobar", referencia);
  }

  function rechazar(p: BandejaRechazarParams | string, motivo?: string) {
    return rpc("bandeja.rechazar", typeof p === "string" ? { ...destino(p), ...(motivo && { motivo }) } : p);
  }

  return {
    transporte: transporte.nombre,
    rpc,
    info: obtenerInfo,
    sistema: { info: obtenerInfo, ping: metodo("sistema.ping") },
    notas: {
      listar: async () => (await rpc("notas.listar")).notas.map((nota) => ({
        ...nota,
        titulo: campoTexto(nota, "titulo") ?? tituloDeRuta(nota.ruta),
      })),
      leer: leerNota,
      escribir: escribirNota,
      crear: crearNota,
    },
    buscar: {
      ask: metodo("buscar.ask"),
      search: metodo("buscar.search"),
      expand: metodo("buscar.expand"),
    },
    decisiones: {
      listar: async () => (await rpc("decisiones.listar")).decisiones
        .map((d) => ({ ...d, vigente: d.estado === "vigente" })),
      decidir: metodo("decisiones.decidir"),
      sustituir: metodo("decisiones.sustituir"),
    },
    bandeja: {
      async listar(): Promise<ElementoBandeja[]> {
        const { decisiones, notas } = await rpc("bandeja.listar");
        rutasBandeja.clear();
        for (const { ruta } of notas) rutasBandeja.add(ruta);
        return [
          ...decisiones.map((d): ElementoBandeja => ({
            id: d.id,
            origen: campoTexto(d.procedencia, "canal") === "ingesta" ? "ingesta"
              : campoTexto(d.procedencia, "canal") === "importar" ? "importacion" : "agente",
            autor: campoTexto(d.procedencia, "autor") || campoTexto(d.procedencia, "agente") || "",
            modelo: campoTexto(d.procedencia, "modelo"),
            fecha: d.fecha,
            texto: d.decision,
            fuente: "decisiones.jsonl",
            avisos: [],
            lote: campoTexto(d, "lote"),
            extracto: campoTexto(d, "extracto"),
            frase: campoTexto(d, "frase"),
          })),
          ...notas.map((n): ElementoBandeja => ({
            id: n.ruta,
            origen: "ingesta",
            autor: "",
            fecha: n.actualizado,
            texto: tituloDeRuta(n.ruta),
            fuente: n.ruta,
            avisos: [],
          })),
        ];
      },
      aprobar,
      rechazar,
    },
    ingesta: {
      analizar: (p: MetodosRpc["ingesta.analizar"]["params"] | string) =>
        rpc("ingesta.analizar", typeof p === "string" ? { archivo: p } : p),
      preparar: (p: IngestaPrepararParams | string, modo?: IngestaPrepararParams["modo"]) =>
        rpc("ingesta.preparar", typeof p === "string" ? { archivo: p, modo: modo ?? "sin-llm" } : p),
      aplicar: (p: MetodosRpc["ingesta.aplicar"]["params"] | string) =>
        rpc("ingesta.aplicar", typeof p === "string" ? { lote: p } : p),
      deshacer: (p: MetodosRpc["ingesta.deshacer"]["params"] | string) =>
        rpc("ingesta.deshacer", typeof p === "string" ? { lote: p } : p),
    },
    privacidad: {
      estado: metodo("privacidad.estado"),
      async fijar(parametros: MetodosRpc["privacidad.fijar"]["params"]) {
        const resultado = await rpc("privacidad.fijar", parametros);
        info = undefined;
        return resultado;
      },
    },
    accesos: { listar: metodo("accesos.listar") },
    informe: { aepd: metodo("informe.aepd") },
    conectar: {
      detectar: metodo("conectar.detectar"),
      aplicar: metodo("conectar.aplicar"),
      restaurar: metodo("conectar.restaurar"),
    },
    salud: { resumen: metodo("salud.resumen") },
    examen: { ejecutar: metodo("examen.ejecutar") },
    cliente: { borrar: metodo("cliente.borrar") },
  };
}

export type Cliente = ReturnType<typeof crearCliente>;
