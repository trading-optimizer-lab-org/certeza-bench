import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { CompletionContext, currentCompletions, startCompletion, type CompletionResult } from "@codemirror/autocomplete";
import { EditorState } from "@codemirror/state";
import { EditorView } from "@codemirror/view";
import { crearCliente, type Cliente } from "../src/api/cliente";
import { crearTransporteFalso } from "../src/api/transporte-falso";
import { ErrorApp, type ElementoBandeja, type Nota, type NotasLeerParams } from "../src/api/tipos";
import { textos } from "../src/i18n";
import { EditorMarkdown, separadorDeLinea } from "../src/editor/EditorMarkdown";
import { cuerpoSinFrontmatter, leerFrontmatter } from "../src/editor/propiedades";
import { buscarWikilinks, fuenteWikilinks, resolverWikilink } from "../src/editor/wikilinks";
import { Bandeja, type ElementoRevisable } from "../src/pantallas/Bandeja";
import { Notas, diferencias } from "../src/pantallas/Notas";

// jsdom no maqueta: CodeMirror pide rectángulos a los rangos de texto.
beforeAll(() => {
  const vacio = () => ({ x: 0, y: 0, width: 0, height: 0, top: 0, left: 0, right: 0, bottom: 0, toJSON: () => ({}) });
  Range.prototype.getBoundingClientRect = vacio as () => DOMRect;
  Range.prototype.getClientRects = (() => ({ length: 0, item: () => null, [Symbol.iterator]: [][Symbol.iterator] })) as unknown as () => DOMRectList;
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const ES = textos("es");
const TODOS = [
  "sistema.info", "notas.listar", "notas.leer", "notas.escribir", "notas.crear", "bandeja.listar",
  "bandeja.aprobar", "bandeja.rechazar", "decisiones.listar", "ingesta.analizar", "ingesta.preparar",
  "ingesta.aplicar", "ingesta.deshacer",
];

const FIBRA =
  "\uFEFF---\r\nconfirmada: 2026-12-01\r\nfuente: contrato firmado\r\nconfianza: cuarentena\r\ntags:\r\n  - fibra\r\n  - contratos\r\n---\r\n# Proveedor de fibra\r\n\r\nCuota: 35 euros.\n[REVISAR] la fecha.\r\n";

interface Almacen {
  [ruta: string]: { contenido: string; etag: string };
}

function clienteCompleto(opciones: { privacidad?: string; almacen?: Almacen } = {}) {
  const base = crearCliente(crearTransporteFalso());
  const almacen: Almacen = opciones.almacen ?? {
    "clientes/proveedor-fibra.md": { contenido: FIBRA, etag: "sha256:1" },
    "procesos/cierre-mensual.md": { contenido: "# Cierre mensual\n\nVer [[proveedor-fibra]].\n", etag: "sha256:2" },
    "notas/reunion-gestor.md": { contenido: "Reunión el 2026-12-15.\n", etag: "sha256:3" },
  };
  let n = 10;
  const notas = {
    listar: base.notas.listar,
    leer: vi.fn(async ({ ruta }: NotasLeerParams) => {
      const a = almacen[ruta];
      if (!a) throw new ErrorApp("NO_ENCONTRADO", "no");
      return { ruta, ...a };
    }),
    escribir: vi.fn(async (ruta: string, contenido: string, etagBase: string) => {
      const a = almacen[ruta];
      if (!a || a.etag !== etagBase) throw new ErrorApp("CONFLICTO", "cambió fuera");
      almacen[ruta] = { contenido, etag: `sha256:${n++}` };
      return { ruta, etag: almacen[ruta]!.etag };
    }),
    crear: vi.fn(async (ruta: string, contenido: string) => {
      if (almacen[ruta]) throw Object.assign(new Error("ya existe"), { codigo: "YA_EXISTE" });
      almacen[ruta] = { contenido, etag: `sha256:${n++}` };
      return { ruta, etag: almacen[ruta]!.etag };
    }),
  };
  const ingesta = {
    analizar: vi.fn(async () => ({ formato: "whatsapp", fuente: "chat", mensajes: 42, nuevos: 40, ya_vistos: 2, lotes: 1 })),
    preparar: vi.fn(async () => ({ lotes: ["lote-1"] })),
    aplicar: vi.fn(async (lote: string) => ({ lote })),
    deshacer: vi.fn(async (lote: string) => ({ lote })),
  };
  const cliente = {
    ...base,
    info: async () => ({ version: "t", privacidad: opciones.privacidad ?? "privado", metodos: TODOS }),
    notas,
    ingesta,
  };
  return { cliente: cliente as unknown as Cliente, notas, ingesta, almacen };
}

function vistaEditor(): EditorView {
  const dom = document.querySelector<HTMLElement>(".cm-editor");
  const vista = dom && EditorView.findFromDOM(dom);
  if (!vista) throw new Error("no hay editor");
  return vista;
}

function escribirEnEditor(texto: string, pos?: number) {
  const v = vistaEditor();
  act(() => {
    const desde = pos ?? v.state.doc.length;
    const antes = v.state.doc.length;
    v.dispatch({ changes: { from: desde, insert: texto }, userEvent: "input.type" });
    // Un CRLF cuenta como un solo salto dentro de CodeMirror: el cursor va tras lo insertado.
    v.dispatch({ selection: { anchor: desde + v.state.doc.length - antes } });
  });
}

async function abrirNota(titulo: string) {
  fireEvent.click(await screen.findByRole("button", { name: titulo }));
  return screen.findByRole("heading", { level: 2, name: titulo });
}

describe("editor: propiedades, wikilinks y separadores", () => {
  it("lee escalares, listas en bloque y en línea sin tocar el texto", () => {
    const props = leerFrontmatter(FIBRA);
    expect(props).toEqual([
      { clave: "confirmada", valor: "2026-12-01" },
      { clave: "fuente", valor: "contrato firmado" },
      { clave: "confianza", valor: "cuarentena" },
      { clave: "tags", valor: ["fibra", "contratos"] },
    ]);
    expect(leerFrontmatter("---\ntags: [a, 'b']\ntitulo: \"x: y\"\n---\n")).toEqual([
      { clave: "tags", valor: ["a", "b"] },
      { clave: "titulo", valor: "x: y" },
    ]);
    expect(leerFrontmatter("# Sin frontmatter\n")).toBeNull();
    expect(leerFrontmatter("---\nsin: cierre\n")).toBeNull();
    expect(cuerpoSinFrontmatter(FIBRA).startsWith("# Proveedor de fibra")).toBe(true);
  });

  it("resuelve wikilinks por ruta, nombre de archivo o título", () => {
    const notas: Nota[] = [
      { ruta: "clientes/proveedor-fibra.md", titulo: "Proveedor de fibra" },
      { ruta: "procesos/cierre-mensual.md", titulo: "Cierre mensual" },
    ];
    expect(buscarWikilinks("a [[x|alias]] b [[y#sec]]").map((w) => w.destino)).toEqual(["x", "y"]);
    expect(resolverWikilink("proveedor-fibra", notas)?.ruta).toBe("clientes/proveedor-fibra.md");
    expect(resolverWikilink("procesos/cierre-mensual", notas)?.ruta).toBe("procesos/cierre-mensual.md");
    expect(resolverWikilink("Cierre mensual", notas)?.ruta).toBe("procesos/cierre-mensual.md");
    expect(resolverWikilink("no-existe", notas)).toBeUndefined();
  });

  it("autocompleta [[ con la lista de notas del proyecto", () => {
    const notas: Nota[] = [{ ruta: "clientes/proveedor-fibra.md", titulo: "Proveedor de fibra" }];
    const estado = EditorState.create({ doc: "Ver [[prov" });
    const r = fuenteWikilinks(() => notas)(new CompletionContext(estado, estado.doc.length, false)) as CompletionResult;
    expect(r.from).toBe(6);
    expect(r.options.map((o) => [o.label, o.apply])).toEqual([["proveedor-fibra", "proveedor-fibra]]"]]);
    const sinEnlace = EditorState.create({ doc: "texto normal" });
    expect(fuenteWikilinks(() => notas)(new CompletionContext(sinEnlace, 5, false))).toBeNull();
  });

  it("elige el separador de línea mayoritario", () => {
    expect(separadorDeLinea("a\r\nb\r\nc\n")).toBe("\r\n");
    expect(separadorDeLinea("a\nb")).toBe("\n");
    expect(separadorDeLinea("sin saltos")).toBe("\n");
  });

  it("CodeMirror conserva los bytes: BOM, CRLF, \\n sueltos y frontmatter", () => {
    const cambios: string[] = [];
    render(
      <EditorMarkdown valor={FIBRA} notas={[]} soloLectura={false} etiqueta="fuente" onCambio={(x) => cambios.push(x)} onAbrirEnlace={() => undefined} />,
    );
    const v = vistaEditor();
    expect(v.state.sliceDoc()).toBe(FIBRA);
    escribirEnEditor("Fin.");
    expect(cambios.at(-1)).toBe(FIBRA + "Fin.");
    act(() => {
      v.dispatch({ changes: { from: v.state.doc.length - 4, to: v.state.doc.length, insert: "" } });
    });
    expect(cambios.at(-1)).toBe(FIBRA);
  });

  it("diferencias por líneas", () => {
    expect(diferencias("a\nb\nc", "a\nB\nc")).toEqual([
      { tipo: " ", linea: "a" },
      { tipo: "-", linea: "b" },
      { tipo: "+", linea: "B" },
      { tipo: " ", linea: "c" },
    ]);
  });
});

describe("pantalla Notas", () => {
  it("abre en vista previa segura y cambia al editor CodeMirror con el texto fuente literal", async () => {
    const { cliente } = clienteCompleto();
    render(<Notas cliente={cliente} t={ES} />);
    await abrirNota("Proveedor de fibra");
    const pestanas = screen.getByRole("tablist", { name: "Modo de vista" });
    expect(within(pestanas).getByRole("tab", { name: "Vista previa segura" }).getAttribute("aria-selected")).toBe("true");
    expect(await screen.findByRole("heading", { level: 1, name: "Proveedor de fibra" })).toBeTruthy();
    // El frontmatter no se pinta en la vista previa.
    expect(screen.queryByText(/confirmada: 2026/)).toBeNull();

    fireEvent.click(within(pestanas).getByRole("tab", { name: "Editar" }));
    expect(document.querySelector(".cm-editor")).not.toBeNull();
    expect(vistaEditor().state.sliceDoc()).toBe(FIBRA);
    expect(screen.getByRole("textbox", { name: "Texto fuente de la nota" })).toBeTruthy();
  });

  it("la vista previa no inserta scripts ni manejadores", async () => {
    const { cliente } = clienteCompleto({
      almacen: {
        "clientes/proveedor-fibra.md": { contenido: "# X <script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n", etag: "sha256:1" },
      },
    });
    render(<Notas cliente={cliente} t={ES} />);
    await abrirNota("Proveedor de fibra");
    expect(await screen.findByText(/^X/)).toBeTruthy();
    expect(document.querySelector("script")).toBeNull();
    expect(document.querySelector("[onerror]")).toBeNull();
  });

  it("panel de propiedades, insignias, enlaces entrantes y decisiones que citan la nota", async () => {
    const { cliente } = clienteCompleto();
    const conDecision = {
      ...cliente,
      decisiones: {
        listar: async () => [
          { id: "dec-9", titulo: "Fibra", decision: "Ver clientes/proveedor-fibra.md", fecha: "2026-12-02", vigente: true },
          { id: "dec-8", titulo: "Otra", decision: "Nada que ver", fecha: "2026-12-01", vigente: true },
        ],
      },
    } as Cliente;
    render(<Notas cliente={conDecision} t={ES} />);
    const lista = await screen.findByRole("region", { name: "Lista de notas" });
    const filaFibra = (await within(lista).findByRole("button", { name: "Proveedor de fibra" })).closest("li");
    await waitFor(() => expect(filaFibra?.textContent).toContain("[REVISAR]"));
    expect(filaFibra?.textContent).toContain("cuarentena");

    await abrirNota("Proveedor de fibra");
    expect(screen.getByText("confirmada")).toBeTruthy();
    expect(screen.getByText("contrato firmado")).toBeTruthy();
    expect(screen.getByText("contratos")).toBeTruthy();
    const entrantes = await screen.findByRole("list", { name: "Enlaces entrantes" });
    expect(within(entrantes).getByRole("button", { name: "Cierre mensual" })).toBeTruthy();
    const citan = screen.getByRole("list", { name: "Decisiones que citan esta nota" });
    expect(citan.textContent).toContain("Fibra");
    expect(citan.textContent).not.toContain("Otra");
  });

  it("Ctrl+S guarda con la huella base y los bytes exactos", async () => {
    const { cliente, notas } = clienteCompleto();
    render(<Notas cliente={cliente} t={ES} />);
    await abrirNota("Proveedor de fibra");
    fireEvent.click(screen.getByRole("tab", { name: "Editar" }));
    // Sin cambios no se escribe nada.
    fireEvent.keyDown(window, { key: "s", ctrlKey: true });
    expect(notas.escribir).not.toHaveBeenCalled();

    escribirEnEditor("Nueva línea.\r\n");
    fireEvent.keyDown(window, { key: "s", ctrlKey: true });
    await waitFor(() => expect(notas.escribir).toHaveBeenCalledTimes(1));
    expect(notas.escribir).toHaveBeenCalledWith("clientes/proveedor-fibra.md", FIBRA + "Nueva línea.\r\n", "sha256:1");
    expect(await screen.findByText("Guardado")).toBeTruthy();
  });

  it("autoguarda tras 1,5 s sin teclear", async () => {
    const { cliente, notas } = clienteCompleto();
    render(<Notas cliente={cliente} t={ES} />);
    await abrirNota("Cierre mensual");
    fireEvent.click(screen.getByRole("tab", { name: "Editar" }));
    vi.useFakeTimers();
    escribirEnEditor("Más.");
    await act(async () => {
      vi.advanceTimersByTime(1400);
    });
    expect(notas.escribir).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(200);
    });
    expect(notas.escribir).toHaveBeenCalledWith(
      "procesos/cierre-mensual.md",
      "# Cierre mensual\n\nVer [[proveedor-fibra]].\nMás.",
      "sha256:2",
    );
  });

  it("conflicto: banda con las 3 acciones; ver diferencias y quedarme con lo de fuera", async () => {
    const { cliente, notas, almacen } = clienteCompleto();
    render(<Notas cliente={cliente} t={ES} />);
    await abrirNota("Cierre mensual");
    fireEvent.click(screen.getByRole("tab", { name: "Editar" }));
    almacen["procesos/cierre-mensual.md"] = { contenido: "# Cierre mensual\n\nCambiado fuera.\n", etag: "sha256:fuera" };
    escribirEnEditor("Lo mío.");
    fireEvent.keyDown(window, { key: "s", ctrlKey: true });

    const banda = await screen.findByRole("alert");
    expect(banda.textContent).toContain("No se ha guardado nada");
    const nombres = within(banda).getAllByRole("button").map((b) => b.textContent);
    expect(nombres).toEqual(["Ver diferencias", "Quedarme con lo de fuera", "Guardar el mío como copia"]);

    fireEvent.click(within(banda).getByRole("button", { name: "Ver diferencias" }));
    expect(banda.querySelector('[data-diferencia="-"]')?.textContent).toBe("- Cambiado fuera.");
    expect([...banda.querySelectorAll('[data-diferencia="+"]')].map((d) => d.textContent)).toEqual([
      "+ Ver [[proveedor-fibra]].",
      "+ Lo mío.",
    ]);

    fireEvent.click(within(banda).getByRole("button", { name: "Quedarme con lo de fuera" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(vistaEditor().state.sliceDoc()).toBe("# Cierre mensual\n\nCambiado fuera.\n");
    expect(almacen["procesos/cierre-mensual.md"]!.contenido).toBe("# Cierre mensual\n\nCambiado fuera.\n");
    // Lo siguiente se guarda sobre la huella de fuera.
    escribirEnEditor("Otra.");
    fireEvent.keyDown(window, { key: "s", ctrlKey: true });
    await waitFor(() => expect(notas.escribir).toHaveBeenLastCalledWith(
      "procesos/cierre-mensual.md", "# Cierre mensual\n\nCambiado fuera.\nOtra.", "sha256:fuera",
    ));
  });

  it("conflicto: guardar el mío como copia sin pisar una copia anterior", async () => {
    const { cliente, notas, almacen } = clienteCompleto();
    almacen["procesos/cierre-mensual-copia.md"] = { contenido: "vieja", etag: "sha256:v" };
    render(<Notas cliente={cliente} t={ES} />);
    await abrirNota("Cierre mensual");
    fireEvent.click(screen.getByRole("tab", { name: "Editar" }));
    almacen["procesos/cierre-mensual.md"] = { contenido: "fuera\n", etag: "sha256:fuera" };
    escribirEnEditor("Lo mío.");
    fireEvent.keyDown(window, { key: "s", ctrlKey: true });
    fireEvent.click(within(await screen.findByRole("alert")).getByRole("button", { name: "Guardar el mío como copia" }));

    expect(await screen.findByText("Tu versión se guardó como procesos/cierre-mensual-copia-2.md.")).toBeTruthy();
    expect(notas.crear).toHaveBeenLastCalledWith("procesos/cierre-mensual-copia-2.md", "# Cierre mensual\n\nVer [[proveedor-fibra]].\nLo mío.");
    expect(almacen["procesos/cierre-mensual-copia.md"]!.contenido).toBe("vieja");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(vistaEditor().state.sliceDoc()).toBe("fuera\n");
  });

  it("Alt+clic sobre un [[enlace]] abre la nota enlazada", async () => {
    const { cliente } = clienteCompleto();
    render(<Notas cliente={cliente} t={ES} />);
    await abrirNota("Cierre mensual");
    fireEvent.click(screen.getByRole("tab", { name: "Editar" }));
    const linea = [...document.querySelectorAll(".cm-line")].find((n) => n.textContent?.includes("[[proveedor-fibra]]"));
    const trozo = [...linea!.querySelectorAll("span")].find((n) => n.textContent === "proveedor-fibra");
    // Sin Alt no navega.
    fireEvent.mouseDown(trozo!);
    expect(screen.getByRole("heading", { level: 2, name: "Cierre mensual" })).toBeTruthy();
    fireEvent.mouseDown(trozo!, { altKey: true });
    expect(await screen.findByRole("heading", { level: 2, name: "Proveedor de fibra" })).toBeTruthy();
  });

  it("al escribir [[ el editor propone las notas del proyecto", async () => {
    const { cliente } = clienteCompleto();
    render(<Notas cliente={cliente} t={ES} />);
    await abrirNota("Reunión con el gestor");
    fireEvent.click(screen.getByRole("tab", { name: "Editar" }));
    escribirEnEditor("Ver [[cierre");
    act(() => {
      startCompletion(vistaEditor());
    });
    // jsdom no pinta la ventanita (no hay maquetación): se mira lo que propone el editor.
    await waitFor(() => expect(currentCompletions(vistaEditor().state).map((c) => c.label)).toContain("cierre-mensual"));
  });

  it("Ctrl+N crea una nota nueva y Ctrl+P busca un archivo", async () => {
    const { cliente, notas } = clienteCompleto();
    render(<Notas cliente={cliente} t={ES} />);
    await screen.findByRole("button", { name: "Cierre mensual" });

    fireEvent.keyDown(window, { key: "n", ctrlKey: true });
    fireEvent.change(screen.getByRole("textbox", { name: "Ruta de la nota nueva" }), { target: { value: "notas/idea" } });
    fireEvent.click(screen.getByRole("button", { name: "Crear" }));
    expect(await screen.findByRole("heading", { level: 2, name: "idea" })).toBeTruthy();
    expect(notas.crear).toHaveBeenCalledWith("notas/idea.md", "# idea\n");

    fireEvent.keyDown(window, { key: "p", ctrlKey: true });
    const dialogo = await screen.findByRole("dialog", { name: "Buscar archivo" });
    fireEvent.change(within(dialogo).getByRole("searchbox"), { target: { value: "reunion" } });
    fireEvent.click(within(dialogo).getByRole("button", { name: "notas/reunion-gestor.md" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Reunión con el gestor" })).toBeTruthy();
  });

  it("sin métodos de escritura: editor de solo lectura y nada que no exista", async () => {
    const cliente = crearCliente(crearTransporteFalso({
      metodos: ["sistema.info", "notas.listar", "notas.leer", "decisiones.listar"],
    }));
    render(<Notas cliente={cliente} t={ES} />);
    await abrirNota("Proveedor de fibra");
    expect(screen.queryByRole("button", { name: "Nueva nota" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Añadir archivos" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Editar" }));
    expect(screen.getByText("Esta memoria todavía no permite guardar desde la app.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Guardar" })).toBeNull();
    expect(vistaEditor().state.readOnly).toBe(true);
  });
});

describe("hoja de ingesta", () => {
  it("soltar, analizar, aplicar sin IA y deshacer", async () => {
    const { cliente, ingesta } = clienteCompleto();
    render(<Notas cliente={cliente} t={ES} />);
    fireEvent.click(await screen.findByRole("button", { name: "Añadir archivos" }));
    const hoja = screen.getByRole("dialog", { name: "Añadir archivos a la memoria" });
    const archivo = Object.assign(new File(["x"], "chat.txt"), { path: "C:\\exportes\\chat.txt" });
    fireEvent.drop(within(hoja).getByTestId("zona-soltar"), { dataTransfer: { files: [archivo] } });
    expect((within(hoja).getByRole("textbox", { name: "Ruta completa del archivo" }) as HTMLInputElement).value).toBe("C:\\exportes\\chat.txt");

    fireEvent.click(within(hoja).getByRole("button", { name: "Analizar" }));
    expect(await within(hoja).findByText("Vista previa (todavía no se ha escrito nada)")).toBeTruthy();
    expect(ingesta.analizar).toHaveBeenCalledWith("C:\\exportes\\chat.txt");
    expect(within(hoja).getByText("42")).toBeTruthy();
    expect(within(hoja).getByRole("radio", { name: "Sin IA (transcripción)" })).toBeTruthy();
    expect(within(hoja).getByRole("radio", { name: "Que lo procese mi IA conectada" })).toBeTruthy();
    expect((within(hoja).getByRole("radio", { name: "Clave de API propia" }) as HTMLInputElement).disabled).toBe(true);
    expect(ingesta.preparar).not.toHaveBeenCalled();

    fireEvent.click(within(hoja).getByRole("button", { name: "Aplicar" }));
    expect(await within(hoja).findByText("Aplicado: 1 lote(s). Puedes deshacerlo.")).toBeTruthy();
    expect(ingesta.preparar).toHaveBeenCalledWith("C:\\exportes\\chat.txt", "sin-llm");
    expect(ingesta.aplicar).toHaveBeenCalledWith("lote-1");

    fireEvent.click(within(hoja).getByRole("button", { name: "Deshacer" }));
    expect(await within(hoja).findByText("Deshecho. La memoria vuelve a estar como antes.")).toBeTruthy();
    expect(ingesta.deshacer).toHaveBeenCalledWith("lote-1");
  });

  it("con la IA conectada solo prepara: no aplica nada por su cuenta", async () => {
    const { cliente, ingesta } = clienteCompleto();
    render(<Notas cliente={cliente} t={ES} />);
    fireEvent.click(await screen.findByRole("button", { name: "Añadir archivos" }));
    const hoja = screen.getByRole("dialog", { name: "Añadir archivos a la memoria" });
    fireEvent.change(within(hoja).getByRole("textbox", { name: "Ruta completa del archivo" }), { target: { value: "C:\\x.json" } });
    fireEvent.click(within(hoja).getByRole("button", { name: "Analizar" }));
    fireEvent.click(await within(hoja).findByRole("radio", { name: "Que lo procese mi IA conectada" }));
    fireEvent.click(within(hoja).getByRole("button", { name: "Aplicar" }));
    expect(await within(hoja).findByText("Preparado: 1 lote(s) esperan a tu IA conectada.")).toBeTruthy();
    expect(ingesta.preparar).toHaveBeenCalledWith("C:\\x.json", "agente");
    expect(ingesta.aplicar).not.toHaveBeenCalled();
  });

  it("en air-gapped no aparece la clave de API propia", async () => {
    const { cliente } = clienteCompleto({ privacidad: "air-gapped" });
    render(<Notas cliente={cliente} t={ES} />);
    fireEvent.click(await screen.findByRole("button", { name: "Añadir archivos" }));
    const hoja = screen.getByRole("dialog", { name: "Añadir archivos a la memoria" });
    fireEvent.change(within(hoja).getByRole("textbox", { name: "Ruta completa del archivo" }), { target: { value: "C:\\x.json" } });
    fireEvent.click(within(hoja).getByRole("button", { name: "Analizar" }));
    expect(await within(hoja).findByRole("radio", { name: "Sin IA (transcripción)" })).toBeTruthy();
    expect(within(hoja).queryByRole("radio", { name: "Clave de API propia" })).toBeNull();
    expect(within(hoja).queryByText(/Clave de API/)).toBeNull();
  });
});

const PENDIENTES: ElementoRevisable[] = [
  {
    id: "q-001", origen: "agente", autor: "Asistente", modelo: "modelo demo", fecha: "2026-12-09",
    texto: "La cuota sube a 39 euros.", fuente: "clientes/proveedor-fibra.md", avisos: [],
    extracto: "Según el correo, la cuota sube a 39 euros desde enero.", frase: "la cuota sube a 39 euros",
  },
  {
    id: "q-002", origen: "ingesta", autor: "Chat", fecha: "2026-12-10", texto: "Reunión el 15.",
    fuente: "notas/reunion-gestor.md", avisos: ["Contiene un número de teléfono"], lote: "L1",
  },
  { id: "q-003", origen: "ingesta", autor: "Chat", fecha: "2026-12-10", texto: "Llamar al gestor.", fuente: "x.md", avisos: [], lote: "L1" },
  { id: "q-004", origen: "ingesta", autor: "Chat", fecha: "2026-12-11", texto: "Otro lote.", fuente: "y.md", avisos: [], lote: "L2" },
];

function clienteBandeja(conAcciones = true) {
  const base = crearCliente(crearTransporteFalso());
  const aprobar = vi.fn(async () => ({ confirmada: true }));
  const rechazar = vi.fn(async () => ({ rechazada: true }));
  const bandeja = conAcciones
    ? { listar: async () => PENDIENTES as ElementoBandeja[], aprobar, rechazar }
    : { listar: async () => PENDIENTES as ElementoBandeja[] };
  const cliente = {
    ...base,
    info: async () => ({ version: "t", privacidad: "privado", metodos: TODOS }),
    bandeja,
  };
  return { cliente: cliente as unknown as Cliente, aprobar, rechazar };
}

function tarjetaActiva(): HTMLElement {
  const activa = document.querySelector<HTMLElement>('.tarjeta[aria-current="true"]');
  if (!activa) throw new Error("sin tarjeta activa");
  return activa;
}

describe("pantalla Bandeja", () => {
  it("muestra origen, autor, modelo, fecha, frase resaltada y avisos de datos personales", async () => {
    const { cliente } = clienteBandeja();
    render(<Bandeja cliente={cliente} t={ES} />);
    await screen.findByText("La cuota sube a 39 euros.");
    expect(screen.getByText(/Agente, Asistente, modelo demo, 2026-12-09/)).toBeTruthy();
    expect(document.querySelector("mark")?.textContent).toBe("la cuota sube a 39 euros");
    expect(screen.getByText("Datos personales: Contiene un número de teléfono")).toBeTruthy();
  });

  it("A aprueba la tarjeta activa; J y K se mueven entre tarjetas", async () => {
    const { cliente, aprobar } = clienteBandeja();
    render(<Bandeja cliente={cliente} t={ES} />);
    await screen.findByText("La cuota sube a 39 euros.");
    expect(tarjetaActiva().textContent).toContain("La cuota sube");
    fireEvent.keyDown(window, { key: "j" });
    expect(tarjetaActiva().textContent).toContain("Reunión el 15.");
    fireEvent.keyDown(window, { key: "j" });
    fireEvent.keyDown(window, { key: "k" });
    expect(tarjetaActiva().textContent).toContain("Reunión el 15.");

    fireEvent.keyDown(window, { key: "a" });
    await waitFor(() => expect(aprobar).toHaveBeenCalledWith("q-002"));
    expect(await screen.findByText("Aprobado.")).toBeTruthy();
    expect(screen.queryByText("Reunión el 15.")).toBeNull();
    expect(aprobar).toHaveBeenCalledTimes(1);
  });

  it("R rechaza y avisa de la papelera de 30 días", async () => {
    const { cliente, rechazar, aprobar } = clienteBandeja();
    render(<Bandeja cliente={cliente} t={ES} />);
    await screen.findByText("La cuota sube a 39 euros.");
    expect(screen.getByText(/30 días en la papelera/)).toBeTruthy();
    fireEvent.keyDown(window, { key: "r" });
    await waitFor(() => expect(rechazar).toHaveBeenCalledWith("q-001"));
    expect(await screen.findByText("Rechazado. Queda 30 días en la papelera de la bandeja.")).toBeTruthy();
    expect(aprobar).not.toHaveBeenCalled();
  });

  it("E edita y aprueba con el texto corregido; las teclas no cuentan mientras se escribe", async () => {
    const { cliente, aprobar, rechazar } = clienteBandeja();
    render(<Bandeja cliente={cliente} t={ES} />);
    await screen.findByText("La cuota sube a 39 euros.");
    fireEvent.keyDown(window, { key: "e" });
    const campo = screen.getByRole("textbox", { name: "Texto corregido" }) as HTMLTextAreaElement;
    expect(campo.value).toBe("La cuota sube a 39 euros.");
    fireEvent.change(campo, { target: { value: "La cuota sube a 40 euros." } });
    fireEvent.keyDown(campo, { key: "r" });
    fireEvent.keyDown(campo, { key: "a" });
    expect(rechazar).not.toHaveBeenCalled();
    expect(aprobar).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Aprobar con este texto" }));
    await waitFor(() => expect(aprobar).toHaveBeenCalledWith("q-001", "La cuota sube a 40 euros."));
  });

  it("nunca hay 'Aprobar todo'; el lote solo aprueba las de su mismo lote de ingesta", async () => {
    const { cliente, aprobar } = clienteBandeja();
    render(<Bandeja cliente={cliente} t={ES} />);
    await screen.findByText("La cuota sube a 39 euros.");
    expect(screen.queryByText(/aprobar todo/i)).toBeNull();
    expect(screen.queryByRole("button", { name: /todo|todas|all/i })).toBeNull();
    // Solo L1 tiene más de una propuesta: un único botón de lote.
    const botones = screen.getAllByRole("button", { name: /de este lote/ });
    expect(botones.map((b) => b.textContent)).toEqual(["Aprobar las 2 propuestas de este lote", "Aprobar las 2 propuestas de este lote"]);

    fireEvent.click(botones[0]!);
    const confirmar = await screen.findByRole("alert");
    expect(confirmar.textContent).toContain("Ninguna de otro lote");
    fireEvent.click(within(confirmar).getByRole("button", { name: "Sí, aprobar el lote" }));
    expect(await screen.findByText("Aprobadas 2 propuestas del lote.")).toBeTruthy();
    expect(aprobar.mock.calls).toEqual([["q-002"], ["q-003"]]);
    expect(screen.getByText("Otro lote.")).toBeTruthy();
    expect(screen.getByText("La cuota sube a 39 euros.")).toBeTruthy();
  });

  it("sin bandeja.aprobar ni bandeja.rechazar solo deja consultar", async () => {
    const { cliente } = clienteBandeja(false);
    render(<Bandeja cliente={cliente} t={ES} />);
    await screen.findByText("La cuota sube a 39 euros.");
    expect(screen.getByText("Esta memoria todavía no permite aprobar ni rechazar desde la app.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Aprobar" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Rechazar" })).toBeNull();
    fireEvent.keyDown(window, { key: "a" });
    expect(screen.getByText("La cuota sube a 39 euros.")).toBeTruthy();
  });
});
