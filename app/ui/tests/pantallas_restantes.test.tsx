import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { crearCliente } from "../src/api/cliente";
import { crearTransporteFalso } from "../src/api/transporte-falso";
import { METODOS, type ClienteConectar, type Transporte } from "../src/api/tipos";
import { textos } from "../src/i18n";
import { Conectar } from "../src/pantallas/Conectar";
import { Decisiones } from "../src/pantallas/Decisiones";
import { Preguntas } from "../src/pantallas/Preguntas";
import { Privacidad } from "../src/pantallas/Privacidad";

const t = textos("es");
const contexto = { t, modo: "privado", metodos: METODOS } as const;

function preparar() {
  const transporte = crearTransporteFalso();
  return { rpc: vi.spyOn(transporte, "rpc"), cliente: crearCliente(transporte) };
}

function pulsa(nombre: string, dentro: ReturnType<typeof within> = screen) {
  fireEvent.click(dentro.getByRole("button", { name: nombre }));
}

function escribe(campo: HTMLElement, value: string) {
  fireEvent.change(campo, { target: { value } });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Preguntas", () => {
  it("Enter pregunta a fecha, muestra la fuente y copia el recibo exacto", async () => {
    const { rpc, cliente } = preparar();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    render(<Preguntas {...contexto} cliente={cliente} />);
    const campo = screen.getByLabelText(t.preguntaEtiqueta);
    escribe(campo, "fibra");
    escribe(screen.getByLabelText("A fecha"), "2026-03-10");
    escribe(screen.getByLabelText("Capa"), "proyecto");
    fireEvent.keyDown(campo, { key: "Enter" });
    expect(await screen.findByText("FIRME")).toBeTruthy();
    expect(screen.getByText("FIRME").closest(".recibo.firme")).toBeTruthy();
    expect(rpc).toHaveBeenCalledWith("buscar.ask", { q: "fibra", recibo: true, a_fecha: "2026-03-10" });
    expect(screen.getByText(/clientes\/proveedor-fibra\.md:L3 ·/)).toBeTruthy();
    expect(screen.getByText("2026-03-01")).toBeTruthy();
    expect(screen.getByText(/Capa proyecto/)).toBeTruthy();
    const recibo = screen.getByText(/^\[RECIBO\]/).textContent;
    expect(recibo).toContain('"El contrato de fibra es con **Operador demo** desde el 2026-03-01."');
    pulsa("Copiar recibo");
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(recibo));
    expect(await screen.findByText("Recibo copiado.")).toBeTruthy();
  });

  it("Ctrl+Enter busca y E expande la primera coincidencia sin interceptar la escritura", async () => {
    const { rpc, cliente } = preparar();
    render(<Preguntas {...contexto} cliente={cliente} />);
    const campo = screen.getByLabelText(t.preguntaEtiqueta);
    escribe(campo, "cuota");
    fireEvent.keyDown(campo, { key: "Enter", ctrlKey: true });
    expect(await screen.findByRole("heading", { name: "Propuesta sobre la fibra" })).toBeTruthy();
    expect(rpc).toHaveBeenCalledExactlyOnceWith("buscar.search", { q: "cuota" });
    fireEvent.keyDown(campo, { key: "e" });
    expect(rpc).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(window, { key: "e" });
    expect(await screen.findByRole("heading", { name: "Texto completo" })).toBeTruthy();
    expect(rpc).toHaveBeenLastCalledWith("buscar.expand", { id: "q-001", q: "cuota" });
  });

  it("muestra la alternativa de VERIFICA y pliega la zona gris de NO CONSTA", async () => {
    const { cliente } = preparar();
    render(<Preguntas {...contexto} cliente={cliente} />);
    const campo = screen.getByLabelText(t.preguntaEtiqueta);
    escribe(campo, "cuota");
    pulsa("Preguntar");
    expect((await screen.findByText("[VERIFICA]")).closest(".recibo.verifica")).toBeTruthy();
    expect(screen.getByText("La propuesta sigue en cuarentena.")).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "Alternativas" })).getByText(/Operador demo/)).toBeTruthy();
    escribe(campo, "sin coincidencia");
    pulsa("Preguntar");
    expect((await screen.findByText("NO CONSTA")).closest(".recibo.no-consta")).toBeTruthy();
    expect(screen.getByText("No hay una coincidencia verificable para la consulta.")).toBeTruthy();
    const zona = screen.getByText("Zona gris");
    expect(zona.closest("details")?.hasAttribute("open")).toBe(false);
    fireEvent.click(zona);
    expect(zona.closest("details")?.hasAttribute("open")).toBe(true);
  });

  it("aplica capa al resultado, no envía parámetros fuera del contrato ni expande coincidencias ocultas", async () => {
    const { cliente, rpc } = preparar();
    render(<Preguntas {...contexto} cliente={cliente} />);
    escribe(screen.getByLabelText(t.preguntaEtiqueta), "fibra");
    escribe(screen.getByLabelText("Capa"), "privada");
    pulsa("Preguntar");
    expect(await screen.findByText(/Sin respuesta en la capa privada/)).toBeTruthy();
    expect(rpc).toHaveBeenCalledExactlyOnceWith("buscar.ask", { q: "fibra", recibo: true });
    fireEvent.keyDown(window, { key: "e" });
    expect(rpc).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Copiar recibo" })).toBeNull();
  });
});

describe("Decisiones", () => {
  it("filtra por estado, procedencia y fechas, y sigue la cadena entera aunque haya filtros", async () => {
    const { cliente } = preparar();
    render(<Decisiones {...contexto} cliente={cliente} />);
    expect(await screen.findByRole("img", { name: "Decisiones en orden cronológico" })).toBeTruthy();
    escribe(screen.getByLabelText("Estado"), "anulada");
    expect(screen.getByRole("heading", { name: "Prueba de copia" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Proveedor anterior" })).toBeNull();
    escribe(screen.getByLabelText("Estado"), "todos");
    escribe(screen.getByLabelText("Autor o agente"), "codex");
    expect(screen.getByRole("heading", { name: "Propuesta sobre la fibra" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Prueba de copia" })).toBeNull();
    escribe(screen.getByLabelText("Autor o agente"), "");
    escribe(screen.getByLabelText("Desde"), "2026-12-01");
    escribe(screen.getByLabelText("Hasta"), "2026-12-01");
    expect(screen.queryByRole("heading", { name: "Proveedor anterior" })).toBeNull();
    pulsa("Ver cadena");
    const cadena = within(screen.getByRole("region", { name: "Historial de sustituciones" }));
    expect(cadena.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      expect.stringContaining("dec-001"), expect.stringContaining("Sustituye a dec-001"),
    ]);
  });

  it("crea, sustituye y escapa texto en el SVG de la línea temporal", async () => {
    const { cliente, rpc } = preparar();
    render(<Decisiones {...contexto} cliente={cliente} />);
    await screen.findByRole("heading", { name: "Proveedor anterior" });
    pulsa("Nueva decisión");
    const titulo = '<script>alert(1)</script>';
    escribe(screen.getByLabelText("Título"), titulo);
    escribe(screen.getByLabelText("Decisión", { exact: true }), "Decisión de prueba");
    escribe(screen.getByLabelText("Motivo"), "Motivo de prueba");
    pulsa("Guardar decisión");
    const encabezado = await screen.findByRole("heading", { name: titulo });
    expect(rpc).toHaveBeenCalledWith("decisiones.decidir", {
      titulo, decision: "Decisión de prueba", motivo: "Motivo de prueba", clave: expect.any(String),
    });
    const svg = screen.getByRole("img", { name: "Decisiones en orden cronológico" });
    expect(Array.from(svg.querySelectorAll("title")).map((e) => e.textContent)).toContain(titulo);
    expect(svg.querySelector("script")).toBeNull();
    pulsa("Sustituir", within(encabezado.closest("li")!));
    escribe(screen.getByLabelText("Título"), "Acuerdo actualizado");
    escribe(screen.getByLabelText("Decisión", { exact: true }), "Cambio de acuerdo");
    pulsa("Guardar sustitución");
    expect(await screen.findByRole("heading", { name: "Acuerdo actualizado" })).toBeTruthy();
    expect(rpc).toHaveBeenCalledWith("decisiones.sustituir", {
      sustituye: "dec-004", titulo: "Acuerdo actualizado", decision: "Cambio de acuerdo",
    });
    expect(within(screen.getByRole("region", { name: "Historial de sustituciones" }))
      .getByText(/Sustituye a dec-004/)).toBeTruthy();
  });

  it("muestra las fórmulas de salud y ejecuta el examen solo al pulsar su botón", async () => {
    const { cliente, rpc } = preparar();
    render(<Decisiones {...contexto} cliente={cliente} />);
    expect(await screen.findByText("Fórmula · 100 × notas verificadas / total de notas")).toBeTruthy();
    expect(screen.getByText("Fórmula · Recuento de decisiones con estado vigente")).toBeTruthy();
    expect(rpc.mock.calls.map(([m]) => m)).not.toContain("examen.ejecutar");
    pulsa("Ejecutar examen");
    expect(await screen.findByText(/3 de 3 aciertos/)).toBeTruthy();
    expect(screen.getByText("Fórmula · 100 × aciertos / preguntas")).toBeTruthy();
    expect(rpc).toHaveBeenCalledWith("examen.ejecutar", undefined);
  });
});

describe("Privacidad", () => {
  it("exige confirmar las bajadas y aplica las subidas directamente", async () => {
    const { cliente, rpc } = preparar();
    const onModo = vi.fn();
    render(<Privacidad {...contexto} cliente={cliente} onModo={onModo} />);
    await screen.findByText(/Origen/);
    const selector = screen.getByLabelText("Modo efectivo");
    escribe(selector, "equipo");
    let dialogo = within(screen.getByRole("dialog", { name: "Confirmar bajada de privacidad" }));
    expect(rpc.mock.calls.map(([m]) => m)).not.toContain("privacidad.fijar");
    pulsa("Cancelar", dialogo);
    expect(screen.queryByRole("dialog")).toBeNull();
    escribe(selector, "equipo");
    dialogo = within(screen.getByRole("dialog"));
    pulsa("Confirmar bajada", dialogo);
    await waitFor(() => expect(onModo).toHaveBeenLastCalledWith("equipo"));
    await waitFor(() => expect((selector as HTMLSelectElement).disabled).toBe(false));
    expect(rpc).toHaveBeenCalledWith("privacidad.fijar", { modo: "equipo", confirmar_bajada: true });
    escribe(selector, "air-gapped");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(onModo).toHaveBeenLastCalledWith("air-gapped"));
    expect(rpc).toHaveBeenCalledWith("privacidad.fijar", { modo: "air-gapped" });
  });

  it("muestra solo las huellas válidas del registro, el kit sin copiar y el informe AEPD", async () => {
    const base = crearTransporteFalso();
    const salida: Transporte = {
      nombre: base.nombre,
      rpc: async (metodo, p) => metodo === "accesos.listar" ? { accesos: [
        { cliente: "codex/1.0", herramienta: "ask", ts: "2026-12-11T10:00:00Z",
          huella: "f".repeat(64), pregunta: "TEXTO_DE_LA_CONSULTA" },
        { cliente: "claude/1.0", herramienta: "ask", ts: "2026-12-11T09:00:00Z", huella: "OTRA_CONSULTA" },
      ] } : base.rpc(metodo, p),
    };
    const rpc = vi.spyOn(salida, "rpc");
    render(<Privacidad {...contexto} cliente={crearCliente(salida)} onModo={vi.fn()} />);
    const tabla = within(await screen.findByRole("table", { name: "Registro de accesos MCP" }));
    expect(tabla.getByText("f".repeat(64))).toBeTruthy();
    expect(tabla.getByText("Sin huella válida")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/TEXTO_DE_LA_CONSULTA|OTRA_CONSULTA/);
    fireEvent.click(screen.getByText("Kit de 24 palabras y rotación MEM3"));
    expect(screen.getAllByText("certeza clave kit")).toHaveLength(2);
    expect(screen.getByText("certeza nube rotar-clave")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /copiar/i })).toBeNull();
    pulsa("¿Qué sabe tu IA?");
    expect(await screen.findByText(/Modo privado. Hay 4 notas/)).toBeTruthy();
    expect(screen.getByText("memoria/.mem/accesos.jsonl")).toBeTruthy();
    expect(rpc).toHaveBeenCalledWith("informe.aepd", undefined);
  });

  it("simula, espera dos confirmaciones y muestra el certificado tras el borrado", async () => {
    const nombreModulo = "node:crypto";
    const { webcrypto }: { webcrypto: Crypto } = await import(/* @vite-ignore */ nombreModulo);
    vi.stubGlobal("crypto", webcrypto);
    const { cliente, rpc } = preparar();
    render(<Privacidad {...contexto} cliente={cliente} onModo={vi.fn()} />);
    escribe(screen.getByLabelText("ID del cliente"), "codex");
    pulsa("Simular borrado");
    expect(await screen.findByRole("heading", { name: "Inventario de codex" })).toBeTruthy();
    expect(rpc.mock.calls.filter(([m]) => m === "cliente.borrar")).toEqual([
      ["cliente.borrar", { cliente: "codex", simular: true }],
    ]);
    expect(screen.queryByRole("button", { name: "Borrar definitivamente" })).toBeNull();
    pulsa("He revisado el inventario");
    const dialogo = within(screen.getByRole("dialog", { name: "Confirmar borrado de cliente" }));
    const boton = dialogo.getByRole<HTMLButtonElement>("button", { name: "Borrar definitivamente" });
    escribe(dialogo.getByLabelText("Confirma el ID del cliente"), "cursor");
    expect(boton.disabled).toBe(true);
    escribe(dialogo.getByLabelText("Confirma el ID del cliente"), "codex");
    expect(boton.disabled).toBe(false);
    fireEvent.click(boton);
    expect(await screen.findByRole("heading", { name: "Certificado de borrado" })).toBeTruthy();
    const certificado = screen.getByText("Certificado de borrado").closest("article")!;
    expect(certificado.querySelector("code")?.textContent).toMatch(/^[a-f0-9]{64}$/);
    expect(rpc).toHaveBeenCalledWith("cliente.borrar", { cliente: "codex", simular: false, confirmar: "codex" });
  });
});

describe("Conectar", () => {
  it("dibuja once tarjetas y exige el diff exacto antes de aplicar y restaurar", async () => {
    const { cliente, rpc } = preparar();
    render(<Conectar {...contexto} cliente={cliente} />);
    const cursor = await screen.findByRole("heading", { name: "Cursor" });
    expect(screen.getAllByRole("heading", { level: 2 })).toHaveLength(11);
    expect(within(cursor.closest("li")!).getByText(/Detectado/)).toBeTruthy();
    const zed = screen.getByRole("heading", { name: "Zed" });
    expect(within(zed.closest("li")!).getByText(/No instalado/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Aplicar cambios" })).toBeNull();
    pulsa("Vista previa de Cursor");
    const original = (await cliente.conectar.detectar()).clientes.find((c) => c.cliente === "cursor");
    const preview = screen.getByRole("region", { name: "Vista previa de Cursor" });
    expect(preview.querySelector("pre")?.textContent).toBe(original?.diff);
    expect(rpc.mock.calls.map(([m]) => m)).not.toContain("conectar.aplicar");
    pulsa("Aplicar cambios", within(preview));
    expect(await within(cursor.closest("li")!).findByText(/Conectado/)).toBeTruthy();
    expect(rpc).toHaveBeenCalledWith("conectar.aplicar", { clientes: ["cursor"], alcance: "usuario" });
    expect(screen.getByLabelText<HTMLInputElement>("ID de la copia previa").value).toBe("respaldo-demo-1");
    pulsa("Restaurar copia previa");
    expect(await screen.findByText("Copia previa restaurada.")).toBeTruthy();
    expect(await within(cursor.closest("li")!).findByText(/Detectado/)).toBeTruthy();
    expect(rpc).toHaveBeenCalledWith("conectar.restaurar", { respaldo: "respaldo-demo-1" });
  });

  it("detiene la aplicación si el diff cambió y presenta la versión que se debe revisar", async () => {
    const base = crearCliente(crearTransporteFalso());
    const detectar = vi.spyOn(base.conectar, "detectar");
    const aplicar = vi.spyOn(base.conectar, "aplicar");
    const { clientes } = await detectar();
    const nuevasFilas = clientes.map((c): ClienteConectar => c.cliente === "cursor"
      ? { ...c, diff: c.diff + "+cambio externo\n" } : c);
    detectar.mockResolvedValueOnce({ clientes }).mockResolvedValue({ clientes: nuevasFilas });
    render(<Conectar {...contexto} cliente={base} />);
    fireEvent.click(await screen.findByRole("button", { name: "Vista previa de Cursor" }));
    pulsa("Aplicar cambios");
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Vista previa de Cursor" }).querySelector("pre")?.textContent)
      .toContain("+cambio externo");
    expect(aplicar).not.toHaveBeenCalled();
  });
});
