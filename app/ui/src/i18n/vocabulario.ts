// Copia de plantilla/vocabulario.json. tests/app.test.tsx comprueba que no se desvíe.
export type Idioma = "es" | "en";
export type Modo = "usuario" | "tecnico";
export type ClaveVocabulario = "decisiones" | "estado" | "notas" | "lecciones";

export const VOCABULARIO: Record<Idioma, Record<ClaveVocabulario, Record<Modo, string>>> = {
  es: {
    decisiones: { tecnico: "Decisiones", usuario: "Acuerdos" },
    estado: { tecnico: "Estado", usuario: "Pendientes" },
    notas: { tecnico: "Notas", usuario: "Expedientes / Notas" },
    lecciones: { tecnico: "Lecciones", usuario: "Reglas aprendidas" },
  },
  en: {
    decisiones: { tecnico: "Decisions", usuario: "Agreements" },
    estado: { tecnico: "Status", usuario: "To do" },
    notas: { tecnico: "Notes", usuario: "Case files / Notes" },
    lecciones: { tecnico: "Lessons", usuario: "Learned rules" },
  },
};

export function termino(idioma: Idioma, modo: Modo, clave: ClaveVocabulario): string {
  return VOCABULARIO[idioma][clave][modo];
}
