// Generado por app/contrato/generar_tipos.py desde app/contrato/app-rpc.schema.json.
// Los tipos del contrato preceden a las extensiones locales de la UI.

/** Linea de memoria/.mem/accesos.jsonl: huella de los argumentos, nunca su texto. */
export interface Acceso {
  /** UTC AAAA-MM-DDTHH:MM:SSZ */
  ts: string;
  herramienta: string;
  /** nombre/version autodeclarado por el cliente MCP, saneado. */
  cliente: string;
  cliente_fiable: boolean;
  resultado: string;
  huella: string;
  ms: number;
}

/** Elemento de `clientes` en `certeza conectar --json`. */
export interface ClienteConectar {
  cliente: IdCliente;
  nombre: string;
  alcance: "usuario" | "proyecto";
  ruta: string | null;
  accion: "crear" | "actualizar" | "igual" | "imprimir" | "rechazado";
  motivo: string;
  avisos: Array<string>;
  diff: string;
  fragmento: string;
  [clave: string]: unknown;
}

/** Igual que cada elemento de GET /v1/decisiones. */
export interface Decision {
  id: IdDecision;
  fecha: string;
  titulo: string;
  decision: string;
  motivo: string;
  descartado: string;
  estado: "vigente" | "sustituida" | "cuarentena";
  confianza: string;
  sustituye: string;
  sustituida_por: string;
  procedencia: Record<string, unknown> | null;
  confirmacion: Record<string, unknown> | null;
  [clave: string]: unknown;
}

/** Huella del contenido en disco, el mismo formato que el ETag de certeza-server. */
export type Etag = string;

/** AAAA-MM-DD */
export type Fecha = string;

/** Clientes de IA que sabe conectar `certeza conectar`. */
export type IdCliente = "antigravity" | "claude-code" | "claude-desktop" | "cline" | "codex" | "continue" | "cursor" | "roo" | "vscode" | "windsurf" | "zed";

export type IdDecision = string;

/** Metrica de `certeza salud --json` y de la tasa de `certeza examen --json`. */
export interface Metrica {
  titulo: string;
  valor: number | null;
  formula: string;
  unidad: string;
  numerador?: number;
  denominador?: number;
  limite?: number;
  porcentaje?: number | null;
  dentro_limite?: boolean | null;
  [clave: string]: unknown;
}

/** Igual que cada elemento de GET /v1/notas. */
export interface NotaListada {
  ruta: RutaMemoria;
  tipo: string;
  tamano: number;
  etag: Etag;
  /** ISO 8601 UTC */
  actualizado: string;
  /** Solo en notas. */
  confianza?: string;
  [clave: string]: unknown;
}

export type Privacidad = "air-gapped" | "privado" | "equipo";

/** Elemento de `mem.py search --json` tal cual lo da el motor. */
export interface ResultadoBusqueda {
  id: string;
  kind: string;
  file: string;
  title: string;
  section: string;
  snippet: string;
  status: string;
  superseded_by?: string | null;
  stale?: boolean;
  stale_git?: boolean;
  stale_days?: number;
  cita_anulada?: boolean;
  score: number;
  origen?: string;
  cuarentena?: boolean;
  [clave: string]: unknown;
}

/** Ruta relativa a memoria/ con / como separador. La valida certeza_app/rutas.py. */
export type RutaMemoria = string;

/** Sin parametros: objeto vacio o ausente. */
export type Vacio = Record<string, never>;

/** accesos.listar (fase 2, implementado): Ultimas lineas del registro de accesos MCP, de la mas nueva a la mas antigua. */
export interface AccesosListarParams {
  limite?: number;
}

/** accesos.listar (fase 2, implementado): Ultimas lineas del registro de accesos MCP, de la mas nueva a la mas antigua. */
export interface AccesosListarResult {
  accesos: Array<Acceso>;
  [clave: string]: unknown;
}

/** bandeja.aprobar (fase 1, implementado): Confirma una decision (id) o una nota (ruta), con el autor. Exactamente una de las dos. */
export type BandejaAprobarParams = {
  id: IdDecision;
} | {
  ruta: RutaMemoria;
};

/** bandeja.aprobar (fase 1, implementado): Confirma una decision (id) o una nota (ruta), con el autor. Exactamente una de las dos. */
export interface BandejaAprobarResult {
  id?: IdDecision;
  ruta?: RutaMemoria;
  confirmada: boolean;
  etag?: Etag;
  [clave: string]: unknown;
}

/** bandeja.listar (fase 1, implementado): Lo pendiente de revisar: decisiones y notas en cuarentena. */
export type BandejaListarParams = Vacio;

/** bandeja.listar (fase 1, implementado): Lo pendiente de revisar: decisiones y notas en cuarentena. */
export interface BandejaListarResult {
  decisiones: Array<Decision>;
  notas: Array<{
    ruta: RutaMemoria;
    etag: Etag;
    actualizado: string;
    [clave: string]: unknown;
  }>;
  [clave: string]: unknown;
}

/** bandeja.rechazar (fase 2, implementado): Rechaza un elemento de la bandeja: pasa a la papelera de la bandeja (30 dias). Lo define el lote A20. */
export type BandejaRechazarParams = {
  id: IdDecision;
  motivo?: string;
} | {
  ruta: RutaMemoria;
  motivo?: string;
};

/** bandeja.rechazar (fase 2, implementado): Rechaza un elemento de la bandeja: pasa a la papelera de la bandeja (30 dias). Lo define el lote A20. */
export interface BandejaRechazarResult {
  rechazada: boolean;
  [clave: string]: unknown;
}

/** buscar.ask (fase 1, implementado): Pregunta con abstencion: banda FIRME, VERIFICA o NO CONSTA, con recibo si se pide. */
export interface BuscarAskParams {
  q: string;
  /** Reformulaciones, como ASK_MAX_ALTS del motor. */
  alt?: Array<string>;
  recibo?: boolean;
  a_fecha?: Fecha;
}

/** buscar.ask (fase 1, implementado): Pregunta con abstencion: banda FIRME, VERIFICA o NO CONSTA, con recibo si se pide. */
export interface BuscarAskResult {
  estado: "respuesta" | "zona_gris" | "sin_resultados" | "premisa_desmentida" | "no_consta";
  banda: "FIRME" | "VERIFICA" | "NO CONSTA" | "";
  ids: Array<string>;
  texto: string;
  pasaje?: string;
  seccion?: string;
  /** Primer resultado del motor (id, file, title...). */
  top?: Record<string, unknown> | null;
  /** Alternativas de VERIFICA o de la zona gris. */
  candidatos?: Array<Record<string, unknown>>;
  texto_zona_gris?: string;
  /** Motivo de la abstencion (meta.abstencion del motor). */
  abstencion?: string;
  /** Linea [RECIBO] archivo:Ln sha256:... "frase". */
  recibo?: string;
  [clave: string]: unknown;
}

/** buscar.expand (fase 1, implementado): Texto completo de un resultado por su id. */
export interface BuscarExpandParams {
  id: string;
  q?: string;
}

/** buscar.expand (fase 1, implementado): Texto completo de un resultado por su id. */
export interface BuscarExpandResult {
  texto: string;
  [clave: string]: unknown;
}

/** buscar.search (fase 1, implementado): Busqueda sin abstencion (mem.py search). */
export interface BuscarSearchParams {
  q: string;
  limite?: number;
  incluir_sustituidas?: boolean;
}

/** buscar.search (fase 1, implementado): Busqueda sin abstencion (mem.py search). */
export interface BuscarSearchResult {
  resultados: Array<ResultadoBusqueda>;
  [clave: string]: unknown;
}

/** cliente.borrar (fase 2, implementado): Borrado por cliente (certeza cliente borrar). Primero simular; el borrado real exige confirmar igual a cliente o responde CONFIRMACION_NECESARIA. */
export interface ClienteBorrarParams {
  cliente: string;
  simular: boolean;
  confirmar?: string;
  purgar_historico?: boolean;
}

/** cliente.borrar (fase 2, implementado): Borrado por cliente (certeza cliente borrar). Primero simular; el borrado real exige confirmar igual a cliente o responde CONFIRMACION_NECESARIA. */
export interface ClienteBorrarResult {
  codigo: number;
  accion: string;
  cliente: string;
  inventario?: Record<string, unknown>;
  certificado?: string;
  certificado_datos?: Record<string, unknown>;
  detalle?: string;
  [clave: string]: unknown;
}

/** conectar.aplicar (fase 1, implementado): Escribe la configuracion con copia previa (certeza conectar --cliente ... --aplicar). */
export interface ConectarAplicarParams {
  clientes: Array<IdCliente>;
  alcance?: "usuario" | "proyecto";
}

/** conectar.aplicar (fase 1, implementado): Escribe la configuracion con copia previa (certeza conectar --cliente ... --aplicar). */
export interface ConectarAplicarResult {
  aplicado: boolean;
  clientes: Array<ClienteConectar>;
  respaldo?: string;
  [clave: string]: unknown;
}

/** conectar.detectar (fase 1, implementado): Vista previa de todos los clientes sin escribir nada (certeza conectar --todos --json). */
export interface ConectarDetectarParams {
  alcance?: "usuario" | "proyecto";
}

/** conectar.detectar (fase 1, implementado): Vista previa de todos los clientes sin escribir nada (certeza conectar --todos --json). */
export interface ConectarDetectarResult {
  clientes: Array<ClienteConectar>;
  [clave: string]: unknown;
}

/** conectar.restaurar (fase 1, implementado): Vuelve a la copia previa (certeza conectar --restaurar <respaldo>). */
export interface ConectarRestaurarParams {
  respaldo: string;
}

/** conectar.restaurar (fase 1, implementado): Vuelve a la copia previa (certeza conectar --restaurar <respaldo>). */
export interface ConectarRestaurarResult {
  ok: boolean;
  ruta?: string;
  [clave: string]: unknown;
}

/** decisiones.decidir (fase 1, implementado): Nueva decision por mem.py decide; nunca se edita decisiones.jsonl como texto. */
export interface DecisionesDecidirParams {
  titulo: string;
  decision: string;
  motivo?: string;
  descartado?: string;
  responde_a?: string;
  /** Idempotencia: la misma clave no crea dos decisiones. */
  clave?: string;
}

/** decisiones.decidir (fase 1, implementado): Nueva decision por mem.py decide; nunca se edita decisiones.jsonl como texto. */
export interface DecisionesDecidirResult {
  id: IdDecision;
  reutilizada: boolean;
  confianza: string;
  [clave: string]: unknown;
}

/** decisiones.listar (fase 1, implementado): Decisiones resueltas (la ultima linea de cada id gana). */
export type DecisionesListarParams = Vacio;

/** decisiones.listar (fase 1, implementado): Decisiones resueltas (la ultima linea de cada id gana). */
export interface DecisionesListarResult {
  decisiones: Array<Decision>;
  [clave: string]: unknown;
}

/** decisiones.sustituir (fase 1, implementado): Sustituye una decision vigente por otra nueva (mem.py supersede). */
export interface DecisionesSustituirParams {
  sustituye: IdDecision;
  titulo: string;
  decision: string;
  motivo?: string;
  descartado?: string;
  responde_a?: string;
}

/** decisiones.sustituir (fase 1, implementado): Sustituye una decision vigente por otra nueva (mem.py supersede). */
export interface DecisionesSustituirResult {
  id: IdDecision;
  reutilizada: boolean;
  confianza: string;
  [clave: string]: unknown;
}

/** examen.ejecutar (fase 2, implementado): Examen lexico sobre una copia temporal; la memoria real no cambia (certeza examen --json). */
export type ExamenEjecutarParams = Vacio;

/** examen.ejecutar (fase 2, implementado): Examen lexico sobre una copia temporal; la memoria real no cambia (certeza examen --json). */
export interface ExamenEjecutarResult {
  ok: boolean;
  aciertos: number;
  preguntas: number;
  tasa: Metrica;
  modo: string;
  detalle: Array<{
    tipo: "vigente" | "sustituida" | "inventada";
    pregunta: string;
    id: string;
    sucesora?: string;
    estado: string;
    ok: boolean;
    [clave: string]: unknown;
  }>;
  [clave: string]: unknown;
}

/** informe.aepd (fase 2, implementado): Informe para la AEPD (certeza informe aepd): hechos medidos, fuentes y el texto Markdown. */
export type InformeAepdParams = Vacio;

/** informe.aepd (fase 2, implementado): Informe para la AEPD (certeza informe aepd): hechos medidos, fuentes y el texto Markdown. */
export interface InformeAepdResult {
  tipo: "aepd";
  hechos: Record<string, unknown>;
  fuentes: Array<string>;
  texto: string;
  [clave: string]: unknown;
}

/** ingesta.analizar (fase 1, implementado): Vista previa de solo lectura de un export (certeza ingerir analizar). `archivo` es la ruta absoluta local que el usuario ha soltado o elegido; nunca UNC. */
export interface IngestaAnalizarParams {
  archivo: string;
  fuente?: string;
  fecha?: Fecha;
  anonimizar_pii?: boolean;
  conservar_pii?: boolean;
}

/** ingesta.analizar (fase 1, implementado): Vista previa de solo lectura de un export (certeza ingerir analizar). `archivo` es la ruta absoluta local que el usuario ha soltado o elegido; nunca UNC. */
export interface IngestaAnalizarResult {
  formato: string;
  fuente: string;
  mensajes: number;
  ruido?: unknown;
  desde?: string;
  hasta?: string;
  orden_fecha?: string;
  orden_ambiguo?: boolean;
  nuevos: number;
  ya_vistos: unknown;
  lotes: number;
  tokens_estimados?: number;
  sensibles?: unknown;
  politica?: unknown;
  conversaciones?: number;
  [clave: string]: unknown;
}

/** ingesta.aplicar (fase 1, implementado): Aplica el resultado de un lote (certeza ingerir aplicar <lote>); con simular no escribe. */
export interface IngestaAplicarParams {
  lote: string;
  simular?: boolean;
}

/** ingesta.aplicar (fase 1, implementado): Aplica el resultado de un lote (certeza ingerir aplicar <lote>); con simular no escribe. */
export interface IngestaAplicarResult {
  lote: string;
  ya_aplicado?: boolean;
  validos?: unknown;
  nuevos?: unknown;
  rechazos?: unknown;
  archivos?: unknown;
  conflictos?: unknown;
  decisiones?: unknown;
  dry_run?: boolean;
  decisiones_creadas?: unknown;
  decisiones_anuladas?: unknown;
  [clave: string]: unknown;
}

/** ingesta.deshacer (fase 1, implementado): Deshace un lote aplicado (certeza ingerir deshacer <lote>). */
export interface IngestaDeshacerParams {
  lote: string;
}

/** ingesta.deshacer (fase 1, implementado): Deshace un lote aplicado (certeza ingerir deshacer <lote>). */
export interface IngestaDeshacerResult {
  lote: string;
  restauradas?: unknown;
  regeneradas?: unknown;
  conflictos?: unknown;
  decisiones_anuladas?: unknown;
  decisiones_reactivadas?: unknown;
  [clave: string]: unknown;
}

/** ingesta.preparar (fase 1, implementado): Parte un export en lotes (certeza ingerir preparar): sin-llm transcribe sin modelo; agente deja el lote para la IA conectada del usuario. */
export interface IngestaPrepararParams {
  archivo: string;
  modo: "sin-llm" | "agente";
  fuente?: string;
  fecha?: Fecha;
  simular?: boolean;
  anonimizar_pii?: boolean;
  conservar_pii?: boolean;
}

/** ingesta.preparar (fase 1, implementado): Parte un export en lotes (certeza ingerir preparar): sin-llm transcribe sin modelo; agente deja el lote para la IA conectada del usuario. */
export interface IngestaPrepararResult {
  fuente: string;
  formato: string;
  modo: string;
  nuevos?: unknown;
  ya_vistos?: unknown;
  ruido?: unknown;
  lotes: unknown;
  tokens_estimados?: number;
  transcripcion?: unknown;
  sensibles?: unknown;
  dry_run?: boolean;
  politica?: unknown;
  [clave: string]: unknown;
}

/** notas.crear (fase 1, implementado): Crea una nota nueva. Si ya existe responde YA_EXISTE y no escribe. */
export interface NotasCrearParams {
  ruta: RutaMemoria;
  contenido: string;
}

/** notas.crear (fase 1, implementado): Crea una nota nueva. Si ya existe responde YA_EXISTE y no escribe. */
export interface NotasCrearResult {
  ruta: RutaMemoria;
  etag: Etag;
  [clave: string]: unknown;
}

/** notas.escribir (fase 1, implementado): Reescribe una nota existente de forma atomica y sin reformatear. Si la huella en disco no es etag_base responde CONFLICTO y no escribe. */
export interface NotasEscribirParams {
  ruta: RutaMemoria;
  contenido: string;
  etag_base: Etag;
}

/** notas.escribir (fase 1, implementado): Reescribe una nota existente de forma atomica y sin reformatear. Si la huella en disco no es etag_base responde CONFLICTO y no escribe. */
export interface NotasEscribirResult {
  ruta: RutaMemoria;
  etag: Etag;
  [clave: string]: unknown;
}

/** notas.leer (fase 1, implementado): Texto UTF-8 de una nota tal cual esta en disco (BOM y CRLF incluidos). Un archivo que no es UTF-8 da NO_ES_TEXTO. */
export interface NotasLeerParams {
  ruta: RutaMemoria;
}

/** notas.leer (fase 1, implementado): Texto UTF-8 de una nota tal cual esta en disco (BOM y CRLF incluidos). Un archivo que no es UTF-8 da NO_ES_TEXTO. */
export interface NotasLeerResult {
  ruta: RutaMemoria;
  contenido: string;
  etag: Etag;
}

/** notas.listar (fase 1, implementado): Arbol de memoria/ con huella de cada archivo. */
export type NotasListarParams = Vacio;

/** notas.listar (fase 1, implementado): Arbol de memoria/ con huella de cada archivo. */
export interface NotasListarResult {
  notas: Array<NotaListada>;
  [clave: string]: unknown;
}

/** privacidad.estado (fase 2, implementado): Modo de privacidad en vigor y su origen (certeza politica ver --json). */
export type PrivacidadEstadoParams = Vacio;

/** privacidad.estado (fase 2, implementado): Modo de privacidad en vigor y su origen (certeza politica ver --json). */
export interface PrivacidadEstadoResult {
  modo: Privacidad;
  modo_proyecto?: string | null;
  origen: string;
  variable?: string | null;
  backends_permitidos: Array<string>;
  guarda_activa: boolean;
  guarda_necesaria: boolean;
  [clave: string]: unknown;
}

/** privacidad.fijar (fase 2, implementado): Cambia el modo (certeza politica fijar). Bajar de nivel sin confirmar_bajada responde CONFIRMACION_NECESARIA. */
export interface PrivacidadFijarParams {
  modo: Privacidad;
  confirmar_bajada?: boolean;
}

/** privacidad.fijar (fase 2, implementado): Cambia el modo (certeza politica fijar). Bajar de nivel sin confirmar_bajada responde CONFIRMACION_NECESARIA. */
export interface PrivacidadFijarResult {
  privacidad: Privacidad;
  modo_efectivo: Privacidad;
  [clave: string]: unknown;
}

/** salud.resumen (fase 2, implementado): Metricas de salud de la memoria (certeza salud --json). */
export type SaludResumenParams = Vacio;

/** salud.resumen (fase 2, implementado): Metricas de salud de la memoria (certeza salud --json). */
export interface SaludResumenResult {
  proyecto: string;
  metricas: Record<string, Metrica>;
  salud: {
    titulo: string;
    valor: number | null;
    unidad: string;
    formula: string;
    indicadores: Record<string, number | null>;
    [clave: string]: unknown;
  };
  [clave: string]: unknown;
}

/** sistema.info (fase 0, implementado): Version, Python, privacidad en vigor, proyecto abierto y metodos que el proceso atiende de verdad. */
export type SistemaInfoParams = Vacio;

/** sistema.info (fase 0, implementado): Version, Python, privacidad en vigor, proyecto abierto y metodos que el proceso atiende de verdad. */
export interface SistemaInfoResult {
  version: string;
  python_version: string;
  privacidad: {
    modo: Privacidad;
    /** proyecto, por defecto, config danado, valor desconocido o CERTEZA_PRIVACIDAD */
    origen: string;
  };
  proyecto: {
    nombre: string;
    carpeta: string;
  };
  metodos_disponibles: Array<string>;
}

/** sistema.ping (fase 0, implementado): Comprueba que el proceso sigue vivo. */
export type SistemaPingParams = Vacio;

/** sistema.ping (fase 0, implementado): Comprueba que el proceso sigue vivo. */
export interface SistemaPingResult {
  ok: true;
}

/** Todos los metodos del contrato. Los que existen de verdad los anuncia sistema.info. */
export interface MetodosRpc {
  "accesos.listar": { params: AccesosListarParams; result: AccesosListarResult };
  "bandeja.aprobar": { params: BandejaAprobarParams; result: BandejaAprobarResult };
  "bandeja.listar": { params: BandejaListarParams; result: BandejaListarResult };
  "bandeja.rechazar": { params: BandejaRechazarParams; result: BandejaRechazarResult };
  "buscar.ask": { params: BuscarAskParams; result: BuscarAskResult };
  "buscar.expand": { params: BuscarExpandParams; result: BuscarExpandResult };
  "buscar.search": { params: BuscarSearchParams; result: BuscarSearchResult };
  "cliente.borrar": { params: ClienteBorrarParams; result: ClienteBorrarResult };
  "conectar.aplicar": { params: ConectarAplicarParams; result: ConectarAplicarResult };
  "conectar.detectar": { params: ConectarDetectarParams; result: ConectarDetectarResult };
  "conectar.restaurar": { params: ConectarRestaurarParams; result: ConectarRestaurarResult };
  "decisiones.decidir": { params: DecisionesDecidirParams; result: DecisionesDecidirResult };
  "decisiones.listar": { params: DecisionesListarParams; result: DecisionesListarResult };
  "decisiones.sustituir": { params: DecisionesSustituirParams; result: DecisionesSustituirResult };
  "examen.ejecutar": { params: ExamenEjecutarParams; result: ExamenEjecutarResult };
  "informe.aepd": { params: InformeAepdParams; result: InformeAepdResult };
  "ingesta.analizar": { params: IngestaAnalizarParams; result: IngestaAnalizarResult };
  "ingesta.aplicar": { params: IngestaAplicarParams; result: IngestaAplicarResult };
  "ingesta.deshacer": { params: IngestaDeshacerParams; result: IngestaDeshacerResult };
  "ingesta.preparar": { params: IngestaPrepararParams; result: IngestaPrepararResult };
  "notas.crear": { params: NotasCrearParams; result: NotasCrearResult };
  "notas.escribir": { params: NotasEscribirParams; result: NotasEscribirResult };
  "notas.leer": { params: NotasLeerParams; result: NotasLeerResult };
  "notas.listar": { params: NotasListarParams; result: NotasListarResult };
  "privacidad.estado": { params: PrivacidadEstadoParams; result: PrivacidadEstadoResult };
  "privacidad.fijar": { params: PrivacidadFijarParams; result: PrivacidadFijarResult };
  "salud.resumen": { params: SaludResumenParams; result: SaludResumenResult };
  "sistema.info": { params: SistemaInfoParams; result: SistemaInfoResult };
  "sistema.ping": { params: SistemaPingParams; result: SistemaPingResult };
}

export type MetodoRpc = keyof MetodosRpc;

/** Valores de error.data.codigo. */
export type CodigoError =
  | "BLOQUEADO_POR_PRIVACIDAD"
  | "CLAVE_DUPLICADA"
  | "CONFIRMACION_NECESARIA"
  | "CONFLICTO"
  | "DEMASIADO_GRANDE"
  | "DEMASIADO_PROFUNDO"
  | "ERROR_INTERNO"
  | "ID_INVALIDO"
  | "JSON_INVALIDO"
  | "LOTE_NO_ADMITIDO"
  | "METODO_NO_PERMITIDO"
  | "NO_ES_TEXTO"
  | "NO_EXISTE"
  | "OCUPADO"
  | "PARAMETRO_DESCONOCIDO"
  | "PARAMETRO_INVALIDO"
  | "PARAMS_NO_OBJETO"
  | "PETICION_INVALIDA"
  | "RUTA_ABSOLUTA"
  | "RUTA_COMPONENTE"
  | "RUTA_DISPOSITIVO"
  | "RUTA_ENLACE"
  | "RUTA_ENLACE_DURO"
  | "RUTA_ESPECIAL"
  | "RUTA_FUERA"
  | "RUTA_ILEGIBLE"
  | "RUTA_LARGA"
  | "RUTA_NOMBRE"
  | "RUTA_NULO"
  | "RUTA_RESERVADA"
  | "RUTA_SEPARADOR"
  | "RUTA_SUBE"
  | "RUTA_UNC"
  | "RUTA_UNIDAD"
  | "RUTA_VACIA"
  | "SECRETO_BLOQUEADO"
  | "SIN_MEMORIA"
  | "YA_EXISTE";

export interface ErrorRpc {
  code: number;
  message: string;
  data?: { codigo: CodigoError | string };
}

export const METODOS = [
  "accesos.listar",
  "bandeja.aprobar",
  "bandeja.listar",
  "bandeja.rechazar",
  "buscar.ask",
  "buscar.expand",
  "buscar.search",
  "cliente.borrar",
  "conectar.aplicar",
  "conectar.detectar",
  "conectar.restaurar",
  "decisiones.decidir",
  "decisiones.listar",
  "decisiones.sustituir",
  "examen.ejecutar",
  "informe.aepd",
  "ingesta.analizar",
  "ingesta.aplicar",
  "ingesta.deshacer",
  "ingesta.preparar",
  "notas.crear",
  "notas.escribir",
  "notas.leer",
  "notas.listar",
  "privacidad.estado",
  "privacidad.fijar",
  "salud.resumen",
  "sistema.info",
  "sistema.ping",
] as const satisfies readonly MetodoRpc[];

export type Metodo = MetodoRpc;
export type ModoPrivacidad = Privacidad;
export type Bandeja = BandejaListarResult;
export interface Nota {
  ruta: string;
  titulo: string;
}
export type RespuestaPregunta = BuscarAskResult;
export type ClienteIa = ClienteConectar;

// Proyección para la pantalla de bandeja original.
export interface ElementoBandeja {
  id: string;
  origen: "agente" | "ingesta" | "importacion";
  autor: string;
  modelo?: string;
  fecha: string;
  texto: string;
  fuente: string;
  avisos: string[];
  lote?: string;
  extracto?: string;
  frase?: string;
}

export class ErrorApp extends Error {
  constructor(readonly codigo: string, mensaje: string) {
    super(mensaje);
    this.name = "ErrorApp";
  }
}

export interface Transporte {
  readonly nombre: "tauri" | "http" | "falso";
  rpc(metodo: Metodo, parametros?: Record<string, unknown>): Promise<unknown>;
}

export type ArgumentosRpc<M extends Metodo> = Record<string, never> extends MetodosRpc[M]["params"]
  ? [parametros?: MetodosRpc[M]["params"]]
  : [parametros: MetodosRpc[M]["params"]];

export type Capacidades = readonly Metodo[] | null;

export const NIVEL_PRIVACIDAD: Record<ModoPrivacidad, number> = {
  "air-gapped": 2,
  privado: 1,
  equipo: 0,
};

export function campoTexto(objeto: Record<string, unknown> | null | undefined, clave: string) {
  const valor = objeto?.[clave];
  return typeof valor === "string" ? valor : undefined;
}

export function esModoPrivacidad(valor: string): valor is ModoPrivacidad {
  return Object.hasOwn(NIVEL_PRIVACIDAD, valor);
}
