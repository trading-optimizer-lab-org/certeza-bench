/** Confianza de una decisión o de una nota. `cuarentena` espera confirmación de una persona. */
export type Confianza = "verificada" | "cuarentena";

/** Respuesta de GET /salud. */
export interface Salud {
  ok: boolean;
  version: string;
  procesos: number;
}

/** Respuesta de POST /v1/ask. */
export interface RespuestaAsk {
  /** Por ejemplo "respuesta", "zona_gris", "sin_resultados" o "premisa_desmentida". */
  estado: string;
  /** "FIRME", "VERIFICA", "NO CONSTA" o cadena vacía. */
  banda: string;
  ids: string[];
  texto: string;
}

/** Una entrada del listado de GET /v1/notas. */
export interface NotaInfo {
  /** Ruta relativa a memoria/, por ejemplo "notas/cliente.md". */
  ruta: string;
  tipo: string;
  tamano: number;
  etag: string;
  actualizado: string;
  /** Solo en notas. */
  confianza?: Confianza;
}

/** Datos de una decisión nueva para POST /v1/decide. Los nombres son los de la API. */
export interface NuevaDecision {
  titulo: string;
  decision: string;
  motivo?: string;
  clave?: string;
  descartado?: string;
  sustituye?: string;
  responde_a?: string;
  agente?: string;
}

/** Respuesta de POST /v1/decide. Las decisiones nuevas entran en cuarentena. */
export interface ResultadoDecide {
  id: string;
  reutilizada: boolean;
  confianza: Confianza;
}

/** Una decisión resuelta de GET /v1/decisiones. */
export interface Decision {
  id: string;
  fecha: string;
  titulo: string;
  decision: string;
  motivo: string;
  descartado: string;
  estado: "vigente" | "sustituida" | "cuarentena";
  confianza: Confianza;
  sustituye: string;
  sustituida_por: string;
  procedencia: Record<string, string> | null;
  confirmacion: Record<string, string> | null;
}

/** Respuesta de GET /v1/cuarentena: lo que falta por confirmar. */
export interface Cuarentena {
  decisiones: Decision[];
  notas: { ruta: string; etag: string; actualizado: string }[];
}

/** Respuesta de POST /v1/confirmar: según se confirme una decisión o una nota. */
export type ResultadoConfirmar =
  | { id: string; confirmada: boolean }
  | { ruta: string; confirmada: boolean; etag: string };
