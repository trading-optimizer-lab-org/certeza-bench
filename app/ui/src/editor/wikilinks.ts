import type { CompletionContext, CompletionResult } from "@codemirror/autocomplete";
import type { Nota } from "../api/tipos";

// [[destino]], [[destino|texto]] y [[destino#seccion]]. El destino es lo que va antes de | o #.
const ENLACE = /\[\[([^\[\]\n|#]+)(?:[#|][^\[\]\n]*)?\]\]/g;

export interface Wikilink {
  destino: string;
  desde: number;
  hasta: number;
}

export function buscarWikilinks(texto: string): Wikilink[] {
  return [...texto.matchAll(ENLACE)].map((m) => ({
    destino: (m[1] ?? "").trim(),
    desde: m.index,
    hasta: m.index + m[0].length,
  }));
}

export function nombreNota(ruta: string): string {
  return (ruta.split("/").pop() ?? ruta).replace(/\.md$/i, "");
}

// Igual que Obsidian: vale la ruta sin .md, el nombre del archivo o el título.
export function resolverWikilink(destino: string, notas: readonly Nota[]): Nota | undefined {
  const buscado = destino.trim().toLowerCase().replace(/\.md$/, "");
  return (
    notas.find((n) => n.ruta.toLowerCase().replace(/\.md$/, "") === buscado) ??
    notas.find((n) => nombreNota(n.ruta).toLowerCase() === buscado) ??
    notas.find((n) => n.titulo.toLowerCase() === buscado)
  );
}

export function enlazaA(texto: string, nota: Nota, notas: readonly Nota[]): boolean {
  return buscarWikilinks(texto).some((w) => resolverWikilink(w.destino, notas)?.ruta === nota.ruta);
}

// Enlace que toca el tramo [desde, hasta] del texto. Un clic da un tramo de ancho cero.
export function wikilinkEn(texto: string, desde: number, hasta = desde): Wikilink | undefined {
  return buscarWikilinks(texto).find((w) =>
    desde === hasta ? w.desde <= desde && desde <= w.hasta : desde < w.hasta && w.desde < hasta,
  );
}

export function fuenteWikilinks(notas: () => readonly Nota[]) {
  return (contexto: CompletionContext): CompletionResult | null => {
    const previo = contexto.matchBefore(/\[\[[^\[\]\n|#]*/);
    if (!previo) return null;
    const cierra = contexto.state.sliceDoc(contexto.pos, contexto.pos + 2) === "]]";
    return {
      from: previo.from + 2,
      validFor: /^[^\[\]\n|#]*$/,
      options: notas().map((n) => {
        const nombre = nombreNota(n.ruta);
        return { label: nombre, detail: n.titulo, apply: cierra ? nombre : nombre + "]]", type: "text" };
      }),
    };
  };
}
