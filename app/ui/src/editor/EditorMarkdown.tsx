import { useEffect, useRef } from "react";
import { autocompletion, closeBrackets } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { markdown } from "@codemirror/lang-markdown";
import { defaultHighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { Compartment, EditorState } from "@codemirror/state";
import { EditorView, keymap } from "@codemirror/view";
import type { Nota } from "../api/tipos";
import { fuenteWikilinks, wikilinkEn } from "./wikilinks";

interface Props {
  // Texto inicial. Para cargar otra nota, el padre cambia la key y el editor se crea de nuevo.
  valor: string;
  notas: readonly Nota[];
  soloLectura: boolean;
  etiqueta: string;
  onCambio: (texto: string) => void;
  onAbrirEnlace: (destino: string) => void;
}

// Las variables del lienzo cambian de tema sin recrear el editor ni perder el historial.
const temaEditor = EditorView.theme(
  {
    "&": { backgroundColor: "transparent", color: "var(--lectura)" },
    "&.cm-focused": { outline: "none" },
    ".cm-scroller": { fontFamily: "var(--fuente-mono)", lineHeight: "1.7" },
    ".cm-content": { padding: "0 0 4rem", caretColor: "var(--acento)" },
    ".cm-line": { padding: "0 2px" },
    ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--acento)", borderLeftWidth: "2px" },
    "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, ::selection": {
      backgroundColor: "color-mix(in srgb, var(--acento) 28%, transparent)",
    },
    ".cm-activeLine": { backgroundColor: "var(--borde)" },
    ".cm-gutters": { backgroundColor: "transparent", border: "none", color: "var(--texto-3)" },
    ".cm-tooltip": { backgroundColor: "var(--panel)", border: "1px solid var(--borde-fuerte)", borderRadius: "8px", color: "var(--texto)" },
    ".cm-tooltip-autocomplete > ul > li[aria-selected]": { backgroundColor: "var(--acento-suave)", color: "var(--texto)" },
  },
);

// El separador que más aparece. Con EditorState.lineSeparator fijado, CodeMirror solo parte por él y
// devuelve los mismos bytes: un \n suelto en una nota CRLF sigue siendo un \n.
export function separadorDeLinea(texto: string): string {
  const crlf = texto.split("\r\n").length - 1;
  const lf = texto.split("\n").length - 1 - crlf;
  const cr = texto.split("\r").length - 1 - crlf;
  if (crlf >= lf && crlf >= cr && crlf > 0) return "\r\n";
  return cr > lf ? "\r" : "\n";
}

export function EditorMarkdown({ valor, notas, soloLectura, etiqueta, onCambio, onAbrirEnlace }: Props) {
  const contenedor = useRef<HTMLDivElement>(null);
  const vista = useRef<EditorView | null>(null);
  const lectura = useRef(new Compartment());
  const ultimo = useRef({ notas, onCambio, onAbrirEnlace });
  ultimo.current = { notas, onCambio, onAbrirEnlace };

  useEffect(() => {
    if (!contenedor.current) return;
    const abrirEn = (view: EditorView, desde: number, hasta: number) => {
      const linea = view.state.doc.lineAt(desde);
      const enlace = wikilinkEn(linea.text, desde - linea.from, Math.min(hasta, linea.to) - linea.from);
      if (!enlace) return false;
      ultimo.current.onAbrirEnlace(enlace.destino);
      return true;
    };
    const view = new EditorView({
      parent: contenedor.current,
      state: EditorState.create({
        doc: valor,
        extensions: [
          EditorState.lineSeparator.of(separadorDeLinea(valor)),
          history(),
          closeBrackets(),
          markdown(),
          syntaxHighlighting(defaultHighlightStyle, { fallback: true }),
          EditorView.lineWrapping,
          temaEditor,
          autocompletion({ override: [fuenteWikilinks(() => ultimo.current.notas)] }),
          keymap.of([
            // Teclado: Alt+Intro abre el enlace donde está el cursor, como Alt+clic.
            { key: "Alt-Enter", run: (v) => abrirEn(v, v.state.selection.main.head, v.state.selection.main.head) },
            ...defaultKeymap,
            ...historyKeymap,
          ]),
          lectura.current.of([EditorState.readOnly.of(soloLectura), EditorView.editable.of(!soloLectura)]),
          EditorView.contentAttributes.of({ "aria-label": etiqueta, "aria-multiline": "true" }),
          EditorView.domEventHandlers({
            mousedown(evento, v) {
              if (!evento.altKey) return false;
              const pos = v.posAtCoords({ x: evento.clientX, y: evento.clientY });
              let abierto = pos !== null && abrirEn(v, pos, pos);
              const objetivo = evento.target;
              if (
                !abierto &&
                objetivo instanceof HTMLElement &&
                objetivo !== v.contentDOM &&
                !objetivo.classList.contains("cm-line") &&
                v.contentDOM.contains(objetivo)
              ) {
                // Si las coordenadas no caen en un enlace, vale el trozo resaltado que se pulsó (no la línea entera).
                const desde = v.posAtDOM(objetivo, 0);
                abierto = abrirEn(v, desde, desde + (objetivo.textContent ?? "").length);
              }
              if (abierto) evento.preventDefault();
              return abierto;
            },
          }),
          EditorView.updateListener.of((u) => {
            // sliceDoc usa el separador de la nota; doc.toString() lo cambiaría por \n.
            if (u.docChanged) ultimo.current.onCambio(u.state.sliceDoc());
          }),
        ],
      }),
    });
    vista.current = view;
    return () => {
      view.destroy();
      vista.current = null;
    };
    // El texto inicial y la etiqueta solo cuentan al crear el editor.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    vista.current?.dispatch({
      effects: lectura.current.reconfigure([
        EditorState.readOnly.of(soloLectura),
        EditorView.editable.of(!soloLectura),
      ]),
    });
  }, [soloLectura]);

  return <div ref={contenedor} className="editor-markdown" data-testid="editor-markdown" />;
}
