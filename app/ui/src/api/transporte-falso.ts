import {
  ErrorApp, METODOS, NIVEL_PRIVACIDAD,
  type BuscarAskParams, type BuscarAskResult, type ClienteConectar, type Decision,
  type DecisionesDecidirParams, type IdCliente, type Metodo, type MetodosRpc, type ModoPrivacidad,
  type NotaListada, type ResultadoBusqueda, type Transporte,
} from "./tipos";

const FECHA = "2026-12-11";
const INSTANTE = FECHA + "T10:00:00Z";
const UTF8 = new TextEncoder();
const NOTAS = [
  { ruta: "clientes/proveedor-fibra.md", titulo: "Proveedor de fibra", contenido: "# Proveedor de fibra\n\nEl contrato de fibra es con **Operador demo** desde el 2026-03-01.\n\n- Cuota: 35 euros al mes.\n- Revisión: 2026-12-01.\n", confianza: "verificada", etag: "sha256:4113c9de253fd76ed8f213ae7a7cbf7341782e6791db25a152d91aca1721e9f9" },
  { ruta: "procesos/cierre-mensual.md", titulo: "Cierre mensual", contenido: "# Cierre mensual\n\n1. Revisar facturas.\n2. Confirmar pagos.\n", confianza: "verificada", etag: "sha256:c8a4598ee0712465f9d6daac0999a02d0ff6ac809a15fd699b89086913ad5c60" },
  { ruta: "notas/reunion-gestor.md", titulo: "Reunión con el gestor", contenido: "# Reunión con el gestor\n\nLa reunión es el 2026-12-15 para revisar el IVA.\n", confianza: "cuarentena", etag: "sha256:7b991d3ef00046da2f27dadb025ab343ced9f731ae7a75a4b8bcfbfddfb0c369" },
  { ruta: "notas/entrega.md", titulo: "Plazo de entrega", contenido: "# Plazo de entrega\n\nPlazo de entrega: 30 días.\n", confianza: "cuarentena", etag: "sha256:994e1e134d7c63a85497ed582cd0433d8597f5701dfc88e88cb0891ca524eb1c" },
];
type NotaDemo = NotaListada & { contenido: string };

function decision(base: Pick<Decision, "id" | "titulo" | "decision"> & Partial<Decision>): Decision {
  return {
    fecha: FECHA, estado: "vigente", confianza: "verificada", motivo: "", descartado: "",
    sustituye: "", sustituida_por: "", procedencia: { autor: "Equipo demo", canal: "consola" },
    confirmacion: null, ...base,
  };
}

const CLIENTES: Record<IdCliente, string> = {
  antigravity: "Antigravity", "claude-code": "Claude Code", "claude-desktop": "Claude Desktop",
  cline: "Cline", codex: "Codex", continue: "Continue", cursor: "Cursor", roo: "Roo Code",
  vscode: "VS Code", windsurf: "Windsurf", zed: "Zed",
};

const INSTALADOS = new Set<string>(["claude-code", "claude-desktop", "codex", "cursor", "vscode"]);
const FRAGMENTO = '{\n  "mcpServers": { "certeza": { "command": "certeza", "args": ["mcp"] } }\n}\n';
const FRASE = "El contrato de fibra es con **Operador demo** desde el 2026-03-01.";
const RUTA_FIBRA = "clientes/proveedor-fibra.md";
const FIRME: ResultadoBusqueda = {
  id: "not-fibra-demo", file: RUTA_FIBRA, kind: "nota", title: "Proveedor de fibra",
  section: "Proveedor de fibra", snippet: FRASE, status: "active", score: 0.96,
  fecha: "2026-03-01", capa: "proyecto", linea: 3,
};
const PROPUESTA: ResultadoBusqueda = {
  id: "q-001", file: "decisiones.jsonl", kind: "decision", title: "Propuesta sobre la fibra",
  section: "", snippet: "La cuota de la fibra sube a 39 euros desde enero.",
  status: "active", score: 0.64, cuarentena: true, fecha: FECHA, capa: "proyecto",
};

const ACCESOS: MetodosRpc["accesos.listar"]["result"]["accesos"] = [
  { ts: INSTANTE, cliente: "codex/1.0", cliente_fiable: false, herramienta: "ask", resultado: "OK",
    huella: "932ae8d0d5760a0c5d6a1e5c2086bbc47ec570ee4d34c1e69085b7348c30f297", ms: 14 },
  { ts: "2026-12-10T09:00:00Z", cliente: "claude-desktop/1.0", cliente_fiable: false,
    herramienta: "expand", resultado: "OK",
    huella: "1c5e5030f5aad5af5d5c02c962c9723d9809275e7cc19da38c9ded75563a4638", ms: 8 },
];

type Manejadores = {
  [M in Metodo]: (p: MetodosRpc[M]["params"]) => MetodosRpc[M]["result"] | Promise<MetodosRpc[M]["result"]>;
};

async function sha256(bytes: Uint8Array<ArrayBuffer>) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function crearTransporteFalso(opciones: { metodos?: readonly Metodo[] } = {}): Transporte {
  const metodos = opciones.metodos ?? METODOS;
  const notas = new Map<string, NotaDemo>(NOTAS.map((n) => [
    n.ruta, { ...n, tipo: "nota", tamano: UTF8.encode(n.contenido).length, actualizado: INSTANTE },
  ]));
  const decisiones = new Map([
    decision({ id: "dec-001", fecha: "2026-11-02", titulo: "Proveedor anterior",
      decision: "Seguir con el operador actual.", estado: "sustituida", sustituida_por: "dec-002" }),
    decision({ id: "dec-002", fecha: "2026-12-01", titulo: "Proveedor de fibra",
      decision: "Cambiar de operador en enero.", sustituye: "dec-001", motivo: "Reducir el coste fijo." }),
    decision({ id: "dec-003", fecha: "2026-12-02", titulo: "Prueba de copia",
      decision: "Hacer una copia de prueba.", estado: "sustituida", anulada: "Prueba cancelada." }),
    decision({ id: PROPUESTA.id, titulo: PROPUESTA.title, decision: PROPUESTA.snippet, estado: "cuarentena",
      confianza: "cuarentena", procedencia: { autor: "Equipo demo", agente: "codex", modelo: "Modelo demo", canal: "mcp" } }),
  ].map((d) => [d.id, d]));
  const claves = new Map<string, string>();
  const lotes = new Map<string, { aplicado: boolean; ruta?: string }>();
  const conectados = new Set<IdCliente>(["claude-desktop"]);
  const respaldos = new Map<string, IdCliente[]>();
  let secuenciaDecision = 3;
  let secuenciaLote = 0;
  let secuenciaRespaldo = 0;
  let privacidad: ModoPrivacidad = "privado";
  let origen = "por defecto";

  function leerNota(ruta: string) {
    const nota = notas.get(ruta);
    if (!nota) throw new ErrorApp("NO_EXISTE", "La nota no existe.");
    return nota;
  }

  async function guardarNota(ruta: string, contenido: string, etagBase?: string, confianza = "verificada") {
    const bytes = UTF8.encode(contenido);
    const etag = "sha256:" + await sha256(bytes);
    if (etagBase !== undefined) {
      if (leerNota(ruta).etag !== etagBase) throw new ErrorApp("CONFLICTO", "La nota ha cambiado.");
    } else if (notas.has(ruta)) {
      throw new ErrorApp("YA_EXISTE", "La nota ya existe.");
    }
    notas.set(ruta, { ruta, contenido, etag, tipo: "nota", tamano: bytes.length, actualizado: INSTANTE, confianza });
    return { ruta, etag };
  }

  function nuevaDecision(p: DecisionesDecidirParams, sustituye = "") {
    const previa = p.clave ? claves.get(p.clave) : undefined;
    if (previa && decisiones.has(previa)) return { id: previa, reutilizada: true, confianza: "verificada" };
    const anterior = sustituye ? decisiones.get(sustituye) : undefined;
    if (sustituye && anterior?.estado !== "vigente") {
      throw new ErrorApp("CONFLICTO", "La decisión que se quiere sustituir debe estar vigente.");
    }
    const id = "dec-" + String(++secuenciaDecision).padStart(3, "0");
    const nueva = decision({ id, titulo: p.titulo, decision: p.decision, motivo: p.motivo ?? "",
      descartado: p.descartado ?? "", sustituye });
    decisiones.set(id, nueva);
    if (anterior) decisiones.set(anterior.id, { ...anterior, estado: "sustituida", sustituida_por: id });
    if (p.clave) claves.set(p.clave, id);
    return { id, reutilizada: false, confianza: nueva.confianza };
  }

  function buscar(q: string, aFecha?: string) {
    const consulta = q.toLowerCase();
    const resultados = [
      ...(consulta.includes("cuota") && decisiones.has(PROPUESTA.id) ? [PROPUESTA] : []),
      ...(/fibra|cuota/.test(consulta) && notas.has(RUTA_FIBRA) ? [FIRME] : []),
    ];
    return resultados.filter((r) => !aFecha || String(r.fecha) <= aFecha);
  }

  function responder({ q, a_fecha, alt, recibo }: BuscarAskParams): BuscarAskResult {
    const candidatos = [...new Map([q, ...alt ?? []].flatMap((consulta) => buscar(consulta, a_fecha))
      .map((r) => [r.id, r])).values()];
    const top = candidatos[0];
    if (!top) return {
      banda: "NO CONSTA", estado: "no_consta", texto: "", ids: [], capa: "proyecto",
      abstencion: "No hay una coincidencia verificable para la consulta.",
      texto_zona_gris: "Puedes reformular la pregunta o revisar las notas relacionadas.",
    };
    if (top.id === PROPUESTA.id) return {
      banda: "VERIFICA", estado: "respuesta", texto: PROPUESTA.snippet, ids: candidatos.map((r) => r.id),
      top, capa: top.capa, abstencion: "La propuesta sigue en cuarentena.", candidatos: candidatos.slice(1),
    };
    const fuente = leerNota(RUTA_FIBRA);
    const lineas = fuente.contenido.split(/\r?\n/);
    const linea = lineas.findIndex((l) => l.includes("Operador demo")) + 1;
    if (!linea) return { banda: "NO CONSTA", estado: "sin_resultados", texto: "", ids: [], capa: "proyecto" };
    const frase = lineas[linea - 1] ?? FRASE;
    return {
      banda: "FIRME", estado: "respuesta", texto: frase, pasaje: frase, top, capa: top.capa, ids: [top.id],
      ...(recibo ? { recibo: `[RECIBO] ${top.file}:L${linea} ${fuente.etag.slice(0, 23)} "${frase}"` } : {}),
    };
  }

  function detectar(alcance: ClienteConectar["alcance"] = "usuario") {
    return Object.entries(CLIENTES).map(([id, nombre]): ClienteConectar => {
      const cliente = id as IdCliente;
      const instalado = INSTALADOS.has(cliente);
      const conectado = conectados.has(cliente);
      const ruta = instalado ? `${alcance}/${cliente}/mcp.json` : null;
      return {
        cliente, nombre, alcance, ruta,
        accion: conectado ? "igual" : instalado ? "actualizar" : "imprimir",
        motivo: instalado ? "" : `No encuentro ${nombre} instalado en este equipo.`, avisos: [],
        fragmento: FRAGMENTO,
        diff: ruta && !conectado
          ? `--- ${ruta}\n+++ ${ruta}\n@@ -1 +1,3 @@\n-{}\n${FRAGMENTO.trimEnd().split("\n").map((l) => "+" + l).join("\n")}\n`
          : "",
      };
    });
  }

  const manejadores: Manejadores = {
    "sistema.info": () => ({
      version: "0.0.0-demo", python_version: "3.12.0",
      privacidad: { modo: privacidad, origen }, proyecto: { nombre: "Proyecto demo", carpeta: "demo/" },
      metodos_disponibles: [...metodos],
    }),
    "sistema.ping": () => ({ ok: true }),
    "notas.listar": () => ({ notas: [...notas.values()].map(({ contenido: _contenido, ...nota }) => nota) }),
    "notas.leer": ({ ruta }) => {
      const { contenido, etag } = leerNota(ruta);
      return { ruta, contenido, etag };
    },
    "notas.escribir": ({ ruta, contenido, etag_base }) => guardarNota(ruta, contenido, etag_base, leerNota(ruta).confianza),
    "notas.crear": ({ ruta, contenido }) => guardarNota(ruta, contenido),
    "buscar.ask": responder,
    "buscar.search": ({ q, limite = 10, incluir_sustituidas }) => ({
      resultados: [...buscar(q), ...[...decisiones.values()].filter((d) =>
        d.id !== PROPUESTA.id && (incluir_sustituidas || d.estado === "vigente")
        && (d.titulo + " " + d.decision).toLowerCase().includes(q.toLowerCase())
      ).map((d): ResultadoBusqueda => ({
        id: d.id, kind: "decision", file: "decisiones.jsonl", title: d.titulo, section: "",
        snippet: d.decision, status: d.estado, score: 0.61, fecha: d.fecha, capa: "proyecto",
        superseded_by: d.sustituida_por,
      }))].slice(0, limite),
    }),
    "buscar.expand": ({ id }) => {
      if (id === FIRME.id) return { texto: leerNota(RUTA_FIBRA).contenido };
      const resultado = decisiones.get(id);
      if (!resultado) throw new ErrorApp("NO_EXISTE", "No se encontró el resultado.");
      return { texto: resultado.decision };
    },
    "decisiones.listar": () => ({ decisiones: structuredClone([...decisiones.values()]) }),
    "decisiones.decidir": (p) => nuevaDecision(p),
    "decisiones.sustituir": (p) => nuevaDecision(p, p.sustituye),
    "bandeja.listar": () => ({
      decisiones: structuredClone([...decisiones.values()].filter((d) => d.estado === "cuarentena")),
      notas: [...notas.values()].filter((n) => n.confianza === "cuarentena")
        .map(({ ruta, etag, actualizado }) => ({ ruta, etag, actualizado })),
    }),
    "bandeja.aprobar": (p) => {
      if ("id" in p) {
        const d = decisiones.get(p.id);
        if (!d) throw new ErrorApp("NO_EXISTE", "La decisión no existe.");
        const confirmada = d.estado === "cuarentena";
        if (confirmada) decisiones.set(d.id, {
          ...d, estado: "vigente", confianza: "verificada", confirmacion: { autor: "Equipo demo", fecha: FECHA },
        });
        return { id: d.id, confirmada };
      }
      const nota = leerNota(p.ruta);
      const confirmada = nota.confianza === "cuarentena";
      if (confirmada) notas.set(p.ruta, { ...nota, confianza: "verificada" });
      return { ruta: p.ruta, confirmada, etag: nota.etag };
    },
    "bandeja.rechazar": (p) => {
      const rechazada = "id" in p
        ? decisiones.get(p.id)?.estado === "cuarentena" && decisiones.delete(p.id)
        : notas.get(p.ruta)?.confianza === "cuarentena" && notas.delete(p.ruta);
      return { rechazada };
    },
    "ingesta.analizar": ({ fuente = "chat-demo", fecha = FECHA, anonimizar_pii, conservar_pii }) => ({
      formato: "texto", fuente, mensajes: 3, nuevos: 2, ya_vistos: 1, lotes: 1, desde: fecha, hasta: fecha,
      sensibles: { telefonos: 1 }, politica: { anonimizar_pii: anonimizar_pii ?? !conservar_pii },
    }),
    "ingesta.preparar": ({ fuente = "chat-demo", modo, simular = false }) => {
      const lote = `lote-demo-${secuenciaLote + 1}`;
      if (!simular) {
        secuenciaLote++;
        lotes.set(lote, { aplicado: false });
      }
      return { fuente, formato: "texto", modo, lotes: [lote], nuevos: 2, ya_vistos: 1, dry_run: simular };
    },
    "ingesta.aplicar": async ({ lote, simular = false }) => {
      const plan = lotes.get(lote);
      if (!plan) throw new ErrorApp("NO_EXISTE", "El lote no existe.");
      if (plan.aplicado) return { lote, ya_aplicado: true };
      const ruta = `notas/importada-${lote}.md`;
      if (!simular) {
        await guardarNota(ruta, "# Conversación importada\n\nPendiente de revisión.\n", undefined, "cuarentena");
        lotes.set(lote, { aplicado: true, ruta });
      }
      return { lote, ya_aplicado: false, validos: 1, nuevos: 1, archivos: [ruta], dry_run: simular };
    },
    "ingesta.deshacer": ({ lote }) => {
      const plan = lotes.get(lote);
      if (!plan?.ruta) throw new ErrorApp("NO_EXISTE", "El lote no está aplicado.");
      notas.delete(plan.ruta);
      lotes.set(lote, { aplicado: false });
      return { lote, restauradas: [plan.ruta], regeneradas: [], conflictos: [] };
    },
    "privacidad.estado": () => ({
      modo: privacidad, modo_proyecto: privacidad, origen, variable: null,
      backends_permitidos: privacidad === "air-gapped" ? [] : ["carpeta"],
      guarda_activa: privacidad === "air-gapped", guarda_necesaria: privacidad === "air-gapped",
    }),
    "privacidad.fijar": ({ modo, confirmar_bajada }) => {
      if (NIVEL_PRIVACIDAD[modo] < NIVEL_PRIVACIDAD[privacidad] && !confirmar_bajada) {
        throw new ErrorApp("CONFIRMACION_NECESARIA", "Confirma el cambio de privacidad.");
      }
      privacidad = modo;
      origen = "proyecto";
      return { privacidad: modo, modo_efectivo: modo };
    },
    "accesos.listar": ({ limite = 50 }) => ({ accesos: structuredClone(ACCESOS.slice(0, limite)) }),
    "informe.aepd": () => ({
      tipo: "aepd", hechos: { modo: privacidad, notas: notas.size, accesos_mcp: ACCESOS.length },
      fuentes: ["memoria/notas/", "memoria/.mem/accesos.jsonl"],
      texto: `# ¿Qué sabe tu IA?\n\nModo ${privacidad}. Hay ${notas.size} notas y ${ACCESOS.length} accesos MCP registrados.`,
    }),
    "conectar.detectar": ({ alcance }) => ({ clientes: detectar(alcance) }),
    "conectar.aplicar": ({ clientes, alcance }) => {
      const planes = detectar(alcance).filter((plan) => clientes.includes(plan.cliente));
      const cambios = planes.filter((plan) => plan.accion === "actualizar" || plan.accion === "crear");
      if (cambios.length === 0) return { aplicado: false, clientes: planes };
      const respaldo = `respaldo-demo-${++secuenciaRespaldo}`;
      respaldos.set(respaldo, cambios.map((plan) => plan.cliente));
      for (const plan of cambios) conectados.add(plan.cliente);
      return { aplicado: true, clientes: planes, respaldo };
    },
    "conectar.restaurar": ({ respaldo }) => {
      const guardado = respaldos.get(respaldo);
      if (!guardado) throw new ErrorApp("NO_EXISTE", "La copia previa no existe.");
      for (const id of guardado) conectados.delete(id);
      respaldos.delete(respaldo);
      return { ok: true, ruta: respaldo };
    },
    "salud.resumen": () => {
      const verificadas = [...notas.values()].filter((n) => n.confianza === "verificada").length;
      const cobertura = notas.size === 0 ? null : 100 * verificadas / notas.size;
      return {
        proyecto: "Proyecto demo",
        metricas: {
          verificadas: { titulo: "Notas verificadas", valor: cobertura, unidad: "%",
            formula: "100 × notas verificadas / total de notas", numerador: verificadas, denominador: notas.size },
          vigentes: { titulo: "Decisiones vigentes", valor: [...decisiones.values()].filter((d) => d.estado === "vigente").length,
            unidad: "decisiones", formula: "Recuento de decisiones con estado vigente" },
        },
        salud: { titulo: "Salud global", valor: cobertura, unidad: "%", formula: "Porcentaje de notas verificadas",
          indicadores: { verificadas: cobertura } },
      };
    },
    "examen.ejecutar": () => ({
      ok: true, aciertos: 3, preguntas: 3, modo: "lexico",
      tasa: { titulo: "Tasa de acierto", valor: 100, unidad: "%", formula: "100 × aciertos / preguntas", numerador: 3, denominador: 3 },
      detalle: [
        { tipo: "vigente", pregunta: "¿Qué operador se eligió en diciembre?", id: "dec-002", estado: "respuesta", ok: true },
        { tipo: "sustituida", pregunta: "¿Sigue vigente el proveedor anterior?", id: "dec-001",
          sucesora: "dec-002", estado: "premisa_desmentida", ok: true },
        { tipo: "inventada", pregunta: "¿Se contrató una segunda línea de fibra?", id: "", estado: "no_consta", ok: true },
      ],
    }),
    "cliente.borrar": async ({ cliente, simular, confirmar }) => {
      if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(cliente)) return { codigo: 2, accion: "cliente_invalido", cliente };
      const ids = [...decisiones.values()].filter((d) => d.procedencia?.agente === cliente).map((d) => d.id);
      const inventario = { cliente, decisiones: ids, local: [], restos_locales: [], nube: { configurada: false } };
      if (simular) return { codigo: 0, accion: "simulado", cliente, inventario };
      if (confirmar !== cliente) throw new ErrorApp("CONFIRMACION_NECESARIA", "Escribe el identificador del cliente.");
      const datos = { cliente, decisiones: ids, fecha: INSTANTE, garantia: "total" };
      const huella_sha256 = await sha256(UTF8.encode(JSON.stringify(datos)));
      for (const id of ids) decisiones.delete(id);
      return {
        codigo: 0, accion: "borrado", cliente, inventario,
        certificado: `memoria/.mem/certificados/borrado-${cliente}.json`,
        certificado_datos: { ...datos, huella_sha256 },
      };
    },
  };

  return {
    nombre: "falso",
    async rpc(metodo, parametros = {}) {
      if (!metodos.includes(metodo)) throw new ErrorApp("NO_DISPONIBLE", `La demostración no ofrece ${metodo}.`);
      // Cada función de la tabla está comprobada contra los parámetros y el resultado del método.
      return manejadores[metodo](parametros as never);
    },
  };
}
