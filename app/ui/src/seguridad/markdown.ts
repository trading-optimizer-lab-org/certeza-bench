import DOMPurify from "dompurify";
import MarkdownIt from "markdown-it";

// html: false escapa cualquier etiqueta escrita en la nota; DOMPurify es la segunda capa.
const md = new MarkdownIt({ html: false, linkify: false });

const ENLACE_SEGURO = /^https?:\/\//i;
// Solo rutas relativas a una imagen común: sin esquema, sin "..", sin barra inicial.
const IMAGEN_SEGURA = /^[A-Za-z0-9_][A-Za-z0-9_\-/]*\.(png|jpe?g|gif|webp)$/i;

DOMPurify.addHook("uponSanitizeAttribute", (_nodo, dato) => {
  if (dato.attrName === "href" && !ENLACE_SEGURO.test(dato.attrValue)) dato.keepAttr = false;
  if (dato.attrName === "src" && !IMAGEN_SEGURA.test(dato.attrValue)) dato.keepAttr = false;
});

const CONFIGURACION = {
  ALLOWED_TAGS: [
    "p", "br", "strong", "em", "del", "code", "pre", "blockquote", "hr",
    "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li",
    "a", "img", "table", "thead", "tbody", "tr", "th", "td",
  ],
  ALLOWED_ATTR: ["href", "src", "alt", "title"],
  ALLOW_DATA_ATTR: false,
  ALLOW_UNKNOWN_PROTOCOLS: false,
};

export function markdownSeguro(fuente: string, { linea = false }: { linea?: boolean } = {}): string {
  const bruto = linea ? md.renderInline(fuente) : md.render(fuente);
  return DOMPurify.sanitize(bruto, CONFIGURACION);
}
