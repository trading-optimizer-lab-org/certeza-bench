import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../src/App";
import { crearCliente } from "../src/api/cliente";
import { crearTransporteFalso } from "../src/api/transporte-falso";
import { crearTransporteHttp } from "../src/api/transporte-http";

const SERVIDOR = "https://equipo.example";
const TOKEN = "clave-de-prueba";
const ETAG = "sha256:" + "a".repeat(64);

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function mostrarApp() {
  render(<StrictMode><App cliente={crearCliente(crearTransporteFalso())} /></StrictMode>);
}

function formulario() {
  fireEvent.click(screen.getByRole("button", { name: "Conectar a equipo" }));
  return {
    url: screen.getByLabelText<HTMLInputElement>("URL del servidor"),
    token: screen.getByLabelText<HTMLInputElement>("Token Bearer"),
  };
}

function conectar() {
  const campos = formulario();
  expect(campos.url.value).toBe(window.location.origin);
  fireEvent.change(campos.url, { target: { value: `${SERVIDOR}/` } });
  fireEvent.change(campos.token, { target: { value: TOKEN } });
  fireEvent.click(screen.getByRole("button", { name: "Conectar a equipo" }));
  return campos;
}

function sinPersistencia() {
  expect(window.localStorage.length).toBe(0);
  expect(document.cookie).toBe("");
  expect(window.location.href).not.toContain(TOKEN);
}

describe("modo equipo", () => {
  it("valida la clave, usa notas del equipo y vuelve a la demostración al desconectar", async () => {
    const enviar = vi.fn(async (url: string, _init: RequestInit) => {
      switch (url) {
        case `${SERVIDOR}/v1/notas`:
          return Response.json({ notas: [{ ruta: "equipo.md", titulo: "Nota del equipo", etag: ETAG }] });
        case `${SERVIDOR}/salud`:
          return Response.json({ ok: true, version: "1.0.0" });
        case `${SERVIDOR}/v1/cuarentena`:
          return Response.json({ decisiones: [], notas: [] });
        default:
          throw new Error(`Petición inesperada: ${url}`);
      }
    });
    vi.stubGlobal("fetch", enviar);
    mostrarApp();
    expect(await screen.findByRole("button", { name: "Proveedor de fibra" })).toBeTruthy();

    conectar();
    expect(await screen.findByRole("button", { name: "Nota del equipo" })).toBeTruthy();
    expect(enviar.mock.calls[0]?.[0]).toBe(`${SERVIDOR}/v1/notas`);
    for (const [url, init] of enviar.mock.calls) {
      expect(url).not.toContain(TOKEN);
      expect(new Headers(init.headers).get("Authorization")).toBe(`Bearer ${TOKEN}`);
      expect(init).toMatchObject({ credentials: "omit", redirect: "error" });
    }
    const signal = enviar.mock.calls[0]?.[1].signal;
    expect(signal?.aborted).toBe(false);
    sinPersistencia();

    const peticiones = enviar.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Desconectar" }));
    expect(signal?.aborted).toBe(true);
    expect(screen.queryByRole("button", { name: "Nota del equipo" })).toBeNull();
    expect(await screen.findByRole("button", { name: "Proveedor de fibra" })).toBeTruthy();
    expect(formulario().token.value).toBe("");
    expect(enviar).toHaveBeenCalledTimes(peticiones);
    sinPersistencia();
  });

  it.each([
    [401, /no acepta esta clave/],
    [403, /permisos de la clave o el origen/],
  ])("muestra el rechazo %s y vacía el campo del token", async (status, mensaje) => {
    const enviar = vi.fn(async (_url: string, _init: RequestInit) => new Response(null, { status }));
    vi.stubGlobal("fetch", enviar);
    mostrarApp();

    const campos = conectar();
    expect((await screen.findByRole("alert")).textContent).toMatch(mensaje);
    expect(screen.queryByRole("button", { name: "Desconectar" })).toBeNull();
    expect(campos.token.value).toBe("");
    expect(enviar).toHaveBeenCalledTimes(1);
    expect(enviar.mock.calls[0]?.[1].signal?.aborted).toBe(true);
    expect(await screen.findByRole("button", { name: "Proveedor de fibra" })).toBeTruthy();
    sinPersistencia();
  });

  it("descarta una validación que termina después de cancelar", async () => {
    let responder: (valor: Response) => void = () => undefined;
    const respuesta = new Promise<Response>((resolve) => { responder = resolve; });
    const enviar = vi.fn((_url: string, _init: RequestInit) => respuesta);
    vi.stubGlobal("fetch", enviar);
    mostrarApp();
    conectar();

    fireEvent.click(screen.getByRole("button", { name: "Cancelar" }));
    await act(async () => responder(Response.json({ notas: [] })));
    expect(enviar.mock.calls[0]?.[1].signal?.aborted).toBe(true);
    expect(screen.queryByRole("button", { name: "Desconectar" })).toBeNull();
    expect(formulario().token.value).toBe("");
    sinPersistencia();
  });

  it("traduce 412 en un conflicto de revisión al guardar", async () => {
    const enviar = vi.fn(async (_url: string, _init: RequestInit) => new Response(null, { status: 412 }));
    const cliente = crearCliente(crearTransporteHttp({ base: SERVIDOR, token: TOKEN, fetch: enviar }));
    await expect(cliente.notas.escribir({ ruta: "equipo.md", contenido: "nueva revisión", etag_base: ETAG }))
      .rejects.toMatchObject({ codigo: "CONFLICTO", message: expect.stringContaining("Vuelve a abrirlo") });
    expect(new Headers(enviar.mock.calls[0]?.[1].headers).get("If-Match")).toBe(`"${ETAG}"`);
  });
});
