import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { App } from "../src/App";
import { crearCliente, type Cliente } from "../src/api/cliente";
import { crearTransporteFalso } from "../src/api/transporte-falso";
import type { Metodo, Transporte } from "../src/api/tipos";
import { VOCABULARIO } from "../src/i18n/vocabulario";
import vocabularioJson from "../../../plantilla/vocabulario.json";

afterEach(() => cleanup());

// Transporte falso en el que un metodo devuelve un valor fijo.
function conValor(metodo: Metodo, valor: unknown): Cliente {
  const base = crearTransporteFalso();
  const transporte: Transporte = {
    nombre: base.nombre,
    rpc: (m, p) => (m === metodo ? Promise.resolve(valor) : base.rpc(m, p)),
  };
  return crearCliente(transporte);
}

function menu(): HTMLElement {
  return screen.getByRole("navigation", { name: /Navegación principal|Main navigation/ });
}

function nombresDelMenu(): string[] {
  return within(menu())
    .getAllByRole("button")
    .map((b) => (b.textContent ?? "").replace(/\d+$/, ""));
}

describe("App", () => {
  it("muestra las seis pantallas con vocabulario de usuario por defecto", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    await within(menu()).findByText("3");
    expect(nombresDelMenu()).toEqual([
      "Expedientes / Notas",
      "Bandeja",
      "Preguntas",
      "Acuerdos",
      "Privacidad y AEPD",
      "Conectar IAs",
    ]);
  });

  it("el selector de vocabulario técnico cambia los nombres", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    await within(menu()).findByText("3");
    fireEvent.change(screen.getByRole("combobox", { name: "Vocabulario" }), {
      target: { value: "tecnico" },
    });
    expect(nombresDelMenu()).toContain("Notas");
    expect(nombresDelMenu()).toContain("Decisiones");
  });

  it("cambiar a inglés cambia el idioma del documento y los textos", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    fireEvent.change(screen.getByRole("combobox", { name: "Idioma" }), { target: { value: "en" } });
    expect(document.documentElement.lang).toBe("en");
    expect(screen.getByRole("navigation", { name: "Main navigation" })).toBeTruthy();
  });

  it("avisa de que los datos son de demostración", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    expect(await screen.findByText(/Datos de demostración/)).toBeTruthy();
  });

  it("Ctrl+K abre la búsqueda rápida y Escape la cierra", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(await screen.findByRole("dialog")).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("Ctrl+K abre la nota seleccionada con las flechas y permite volver a otra por ruta", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    await screen.findByRole("heading", { name: "Proveedor de fibra", level: 1 });
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const dialogo = await screen.findByRole("dialog");
    const campo = within(dialogo).getByRole("combobox");
    await within(dialogo).findByRole("option", { name: /Cierre mensual/ });
    fireEvent.change(campo, { target: { value: ".md" } });
    fireEvent.keyDown(campo, { key: "ArrowDown" });
    expect(within(dialogo).getByRole("option", { selected: true }).textContent).toContain("Cierre mensual");
    fireEvent.submit(campo.closest("form")!);
    await screen.findByRole("heading", { name: "Cierre mensual", level: 1 });
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const otra = await screen.findByRole("dialog");
    fireEvent.change(within(otra).getByRole("combobox"), { target: { value: "notas/entrega.md" } });
    fireEvent.click(await within(otra).findByRole("option", { name: /Plazo de entrega/ }));
    await screen.findByRole("heading", { name: "Plazo de entrega", level: 1 });
  });

  it("oculta el inspector vacío hasta que se solicita y conserva la ruta en cabecera", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    const boton = await screen.findByRole("button", { name: "Inspector" });
    expect(boton.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByRole("heading", { level: 2, name: "Proveedor de fibra" }).textContent).toContain("proveedor-fibra.md");
    fireEvent.click(boton);
    expect(screen.getByRole("complementary", { name: "Inspector" })).toBeTruthy();
    fireEvent.click(boton);
    expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull();
  });

  it("la bandeja muestra el contador de pendientes", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    expect(await within(menu()).findByText("3")).toBeTruthy();
  });

  it("una nota con script se muestra sin ejecutar ni insertar el script", async () => {
    const cliente = conValor("notas.leer", {
      ruta: "clientes/proveedor-fibra.md",
      contenido: "# Hola <script>alert(1)</script>\n\n<img src=x onerror=alert(1)>",
      etag: "sha256:" + "a".repeat(64),
    });
    render(<App cliente={cliente} />);
    fireEvent.click(await screen.findByRole("button", { name: "Proveedor de fibra" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Proveedor de fibra" })).toBeTruthy();
    // El script aparece como texto visible, escapado; no como elemento.
    expect(await screen.findByText(/^Hola/)).toBeTruthy();
    expect(document.querySelector("script")).toBeNull();
    expect(document.querySelector("[onerror]")).toBeNull();
  });

  it("preguntas da los tres resultados posibles", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    fireEvent.click(await screen.findByRole("button", { name: /Preguntas/ }));
    const campo = await screen.findByLabelText("Escribe tu pregunta");
    const enviar = screen.getByRole("button", { name: "Preguntar" });

    fireEvent.change(campo, { target: { value: "fibra" } });
    fireEvent.click(enviar);
    expect(await screen.findByText("FIRME")).toBeTruthy();

    fireEvent.change(campo, { target: { value: "cuota" } });
    fireEvent.click(enviar);
    expect(await screen.findByText("[VERIFICA]")).toBeTruthy();

    fireEvent.change(campo, { target: { value: "otra cosa" } });
    fireEvent.click(enviar);
    expect(await screen.findByText("NO CONSTA")).toBeTruthy();
  });

  it("sin nada pendiente muestra el estado vacío y no inventa filas", async () => {
    render(<App cliente={conValor("bandeja.listar", { decisiones: [], notas: [] })} />);
    fireEvent.click(await screen.findByRole("button", { name: /Bandeja/ }));
    expect(await screen.findByText("No hay nada pendiente de revisar.")).toBeTruthy();
  });

  it("espera al anuncio del motor y solo muestra sus capacidades", async () => {
    const base = crearTransporteFalso({ metodos: ["sistema.info", "buscar.ask"] });
    const rpc = vi.spyOn(base, "rpc");
    render(<App cliente={crearCliente(base)} />);
    expect(screen.queryByRole("button", { name: "Conectar IAs" })).toBeNull();
    expect(await screen.findByRole("heading", { name: "Preguntas" })).toBeTruthy();
    expect(nombresDelMenu()).toEqual(["Preguntas"]);
    expect(screen.queryByRole("button", { name: "Buscar sin abstención" })).toBeNull();
    expect(rpc.mock.calls.map(([m]) => m)).toEqual(["sistema.info"]);
  });

  it("propaga la privacidad efectiva desde el motor y refresca el modo del lateral", async () => {
    render(<App cliente={crearCliente(crearTransporteFalso())} />);
    fireEvent.click(await screen.findByRole("button", { name: "Privacidad y AEPD" }));
    const modo = screen.getByRole("combobox", { name: "Modo efectivo" });
    fireEvent.change(modo, { target: { value: "air-gapped" } });
    await waitFor(() => {
      expect(document.querySelector(".privacidad")?.textContent).toBe("air-gapped");
    });
    fireEvent.click(screen.getByRole("button", { name: "Preguntas" }));
    expect((screen.getByRole("option", { name: "Equipo" }) as HTMLOptionElement).disabled).toBe(true);
  });

  it("vocabulario.ts es igual a plantilla/vocabulario.json", () => {
    expect(VOCABULARIO).toEqual(vocabularioJson);
  });
});
