// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import esquema from "../../contrato/app-rpc.schema.json";
import { crearCliente } from "../src/api/cliente";
import { crearTransporteFalso } from "../src/api/transporte-falso";
import { crearTransporteHttp } from "../src/api/transporte-http";
import { crearTransporteTauri } from "../src/api/transporte-tauri";
import { ErrorApp, METODOS, type Metodo, type Transporte } from "../src/api/tipos";

const ETAG = "sha256:" + "a".repeat(64);
const BASE = "http://127.0.0.1:8800";
const METODOS_HTTP = METODOS.filter((m) => esquema["x-metodos"][m].servidor !== null);
const SOLO_ESCRITORIO = METODOS.filter((m) => esquema["x-metodos"][m].servidor === null);

beforeEach(() => vi.stubGlobal("window", {}));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("contrato y transporte Tauri", () => {
  it("expone exactamente los 29 métodos del esquema", () => {
    expect(METODOS).toHaveLength(29);
    expect([...METODOS].sort()).toEqual(Object.keys(esquema["x-metodos"]).sort());
  });

  it("envía el nombre y los parámetros del esquema al comando rpc", async () => {
    const resultado = { estado: "respuesta", banda: "FIRME", ids: ["not-1"], texto: "fibra" };
    const invoke = vi.fn().mockResolvedValue(resultado);
    window.__TAURI_INTERNALS__ = { invoke };
    const parametros = { q: "fibra", recibo: true, a_fecha: "2026-03-01" };
    expect(await crearCliente(crearTransporteTauri()).buscar.ask(parametros)).toEqual(resultado);
    expect(invoke).toHaveBeenCalledWith("rpc", { metodo: "buscar.ask", parametros });
  });

  it("conserva los errores estructurados de Rust y los fallos sin código", async () => {
    const invoke = vi.fn()
      .mockRejectedValueOnce({ codigo: -32000, mensaje: "Confirma", datos: { codigo: "CONFIRMACION_NECESARIA" } })
      .mockRejectedValueOnce({ codigo: -32601, mensaje: "Method not found" })
      .mockRejectedValueOnce("disco lleno");
    window.__TAURI_INTERNALS__ = { invoke };
    const tauri = crearTransporteTauri();
    await expect(tauri.rpc("privacidad.fijar", { modo: "equipo" })).rejects.toMatchObject({
      codigo: "CONFIRMACION_NECESARIA", message: "Confirma",
    });
    await expect(tauri.rpc("notas.listar")).rejects.toMatchObject({ codigo: "METODO_NO_PERMITIDO" });
    await expect(tauri.rpc("notas.listar")).rejects.toBeInstanceOf(ErrorApp);
  });

  it("sin Tauri devuelve NO_DISPONIBLE", async () => {
    await expect(crearTransporteTauri().rpc("sistema.info")).rejects.toMatchObject({ codigo: "NO_DISPONIBLE" });
  });
});

describe("transporte HTTP", () => {
  function preparar(...respuestas: Response[]) {
    const enviar = vi.fn<(url: string, init: RequestInit) => Promise<Response>>();
    for (const res of respuestas) enviar.mockResolvedValueOnce(res);
    return { enviar, cliente: crearCliente(crearTransporteHttp({ base: BASE, token: "prueba", fetch: enviar })) };
  }

  it("adapta /salud y anuncia solo los equivalentes de HTTP", async () => {
    const { enviar, cliente } = preparar(
      Response.json({ ok: true, version: "1.2.3", procesos: 2 }),
      Response.json({ ok: true, version: "1.2.3", procesos: 2 }),
    );
    expect(await cliente.sistema.info()).toEqual({
      version: "1.2.3", python_version: "", privacidad: { modo: "equipo", origen: "servidor" },
      proyecto: { nombre: "", carpeta: "" }, metodos_disponibles: METODOS_HTTP,
    });
    expect(await cliente.sistema.ping()).toEqual({ ok: true });
    expect(enviar.mock.calls.map(([url]) => url)).toEqual([`${BASE}/salud`, `${BASE}/salud`]);
  });

  it("envía Bearer sin cookies y normaliza los ETags en listas", async () => {
    const nota = { ruta: "a.md", tipo: "nota", tamano: 3, etag: `"${ETAG}"`, actualizado: "2026-12-11" };
    const { enviar, cliente } = preparar(Response.json({ notas: [nota] }));
    expect(await cliente.rpc("notas.listar")).toEqual({ notas: [{ ...nota, etag: ETAG }] });
    const llamada = enviar.mock.calls[0];
    expect(llamada?.[0]).toBe(`${BASE}/v1/notas`);
    expect(llamada?.[1].credentials).toBe("omit");
    expect(new Headers(llamada?.[1].headers).get("Authorization")).toBe("Bearer prueba");
  });

  it("preserva BOM y CRLF al leer y escribir y usa If-Match", async () => {
    const contenido = "\uFEFF# Hola\r\n";
    const ruta = "notas/proveedor fibra.md";
    const { enviar, cliente } = preparar(
      new Response(contenido, { headers: { ETag: `"${ETAG}"` } }),
      Response.json({ ok: true, etag: `"${ETAG}"` }),
    );
    expect(await cliente.notas.leer({ ruta })).toEqual({ ruta, contenido, etag: ETAG });
    expect(await cliente.notas.escribir({ ruta, contenido, etag_base: ETAG })).toEqual({ ruta, etag: ETAG });
    expect(enviar.mock.calls.map(([url]) => url)).toEqual(Array(2).fill(`${BASE}/v1/notas/notas/proveedor%20fibra.md`));
    const init = enviar.mock.calls[1]?.[1];
    expect(init).toMatchObject({ method: "PUT", body: contenido });
    expect(new Headers(init?.headers).get("If-Match")).toBe(`"${ETAG}"`);
    await expect(cliente.notas.leer({ ruta: "../privada.md" })).rejects.toMatchObject({ codigo: "PARAMETRO_INVALIDO" });
    expect(enviar).toHaveBeenCalledTimes(2);
  });

  it("distingue texto inválido de notas UTF-8", async () => {
    const { cliente } = preparar(new Response(new Uint8Array([0xff, 0x00]), { headers: { ETag: ETAG } }));
    await expect(cliente.notas.leer({ ruta: "nota.md" })).rejects.toMatchObject({ codigo: "NO_ES_TEXTO" });
  });

  it("crear comprueba existencia y escribe sin If-Match solo ante 404", async () => {
    const { enviar, cliente } = preparar(
      new Response(null), new Response(null, { status: 404 }), Response.json({ etag: ETAG }),
    );
    const datos = { ruta: "a.md", contenido: "texto" };
    await expect(cliente.notas.crear(datos)).rejects.toMatchObject({ codigo: "YA_EXISTE" });
    expect(enviar).toHaveBeenCalledTimes(1);
    expect(await cliente.notas.crear(datos)).toMatchObject({ etag: ETAG });
    expect(enviar.mock.calls.map(([, init]) => init.method)).toEqual(["HEAD", "HEAD", "PUT"]);
    expect(new Headers(enviar.mock.calls[2]?.[1].headers).has("If-Match")).toBe(false);
  });

  it("envía solo los parámetros admitidos por ask y conserva la respuesta parcial", async () => {
    const resultado = { estado: "respuesta", banda: "FIRME", texto: "ok", ids: ["not-1"] };
    const { cliente, enviar } = preparar(Response.json(resultado));
    expect(await cliente.buscar.ask({ q: "fibra", alt: ["operador"], recibo: true })).toEqual(resultado);
    expect(enviar.mock.calls[0]?.[0]).toBe(`${BASE}/v1/ask`);
    expect(enviar.mock.calls[0]?.[1]).toMatchObject({ method: "POST", body: '{"q":"fibra","alt":["operador"]}' });
    await expect(cliente.buscar.ask({ q: "fibra", a_fecha: "2026-01-01" })).rejects.toMatchObject({ codigo: "NO_DISPONIBLE" });
    expect(enviar).toHaveBeenCalledTimes(1);
  });

  it("conserva envoltorios, cuerpos y rutas para expandir, decidir, sustituir y revisar", async () => {
    const { cliente, enviar } = preparar(
      Response.json({ texto: "nota" }), Response.json({ decisiones: [] }),
      Response.json({ id: "dec-1", reutilizada: false, confianza: "cuarentena" }),
      Response.json({ id: "dec-2", reutilizada: false, confianza: "cuarentena" }),
      Response.json({ decisiones: [], notas: [] }), Response.json({ confirmada: true, id: "dec-2" }),
    );
    await expect(cliente.buscar.expand({ id: "not-1", q: "fibra" })).resolves.toEqual({ texto: "nota" });
    await expect(cliente.rpc("decisiones.listar")).resolves.toEqual({ decisiones: [] });
    await expect(cliente.decisiones.decidir({ titulo: "A", decision: "B" })).resolves.toMatchObject({ confianza: "cuarentena" });
    await expect(cliente.decisiones.sustituir({ sustituye: "dec-1", titulo: "C", decision: "D" })).resolves.toMatchObject({ id: "dec-2" });
    await expect(cliente.rpc("bandeja.listar")).resolves.toEqual({ decisiones: [], notas: [] });
    await expect(cliente.bandeja.aprobar({ id: "dec-2" })).resolves.toEqual({ confirmada: true, id: "dec-2" });
    expect(enviar.mock.calls.map(([url]) => url.replace(BASE, ""))).toEqual([
      "/v1/expand", "/v1/decisiones", "/v1/decide", "/v1/decide", "/v1/cuarentena", "/v1/confirmar",
    ]);
    expect(enviar.mock.calls.map(([, init]) => init.body)).toEqual([
      '{"id":"not-1","q":"fibra"}', undefined, '{"titulo":"A","decision":"B"}',
      '{"sustituye":"dec-1","titulo":"C","decision":"D"}', undefined, '{"id":"dec-2"}',
    ]);
  });

  it.each([[401, "NO_AUTORIZADO"], [403, "PROHIBIDO"], [404, "NO_EXISTE"], [412, "CONFLICTO"]])(
    "traduce %s a %s", async (status, codigo) => {
      const { cliente } = preparar(new Response(null, { status }));
      await expect(cliente.notas.listar()).rejects.toMatchObject({ codigo });
    },
  );

  it("rechaza los métodos de escritorio sin llamar a la red", async () => {
    const enviar = vi.fn();
    const transporte = crearTransporteHttp({ base: BASE, token: "prueba", fetch: enviar });
    for (const metodo of SOLO_ESCRITORIO) {
      await expect(transporte.rpc(metodo)).rejects.toMatchObject({ codigo: "NO_DISPONIBLE" });
    }
    expect(enviar).not.toHaveBeenCalled();
  });
});

describe("fachada y demostración", () => {
  it("produce resultados del esquema para los 29 métodos", async () => {
    const t = crearTransporteFalso();
    const respuestas: Record<Metodo, unknown> = {
      "sistema.info": await t.rpc("sistema.info"),
      "sistema.ping": await t.rpc("sistema.ping"),
      "notas.listar": await t.rpc("notas.listar"),
      "notas.leer": await t.rpc("notas.leer", { ruta: "clientes/proveedor-fibra.md" }),
      "notas.crear": await t.rpc("notas.crear", { ruta: "creada.md", contenido: "creada" }),
      "notas.escribir": await t.rpc("notas.escribir", {
        ruta: "clientes/proveedor-fibra.md", contenido: "Operador demo",
        etag_base: "sha256:4113c9de253fd76ed8f213ae7a7cbf7341782e6791db25a152d91aca1721e9f9",
      }),
      "buscar.ask": await t.rpc("buscar.ask", { q: "fibra", recibo: true }),
      "buscar.search": await t.rpc("buscar.search", { q: "fibra" }),
      "buscar.expand": await t.rpc("buscar.expand", { id: "not-fibra-demo" }),
      "decisiones.listar": await t.rpc("decisiones.listar"),
      "decisiones.decidir": await t.rpc("decisiones.decidir", { titulo: "A", decision: "B" }),
      "decisiones.sustituir": await t.rpc("decisiones.sustituir", { sustituye: "dec-002", titulo: "C", decision: "D" }),
      "bandeja.listar": await t.rpc("bandeja.listar"),
      "bandeja.aprobar": await t.rpc("bandeja.aprobar", { id: "q-001" }),
      "bandeja.rechazar": await t.rpc("bandeja.rechazar", { ruta: "notas/entrega.md" }),
      "ingesta.analizar": await t.rpc("ingesta.analizar", { archivo: "/demo/conversacion.txt" }),
      "ingesta.preparar": await t.rpc("ingesta.preparar", { archivo: "/demo/conversacion.txt", modo: "sin-llm" }),
      "ingesta.aplicar": await t.rpc("ingesta.aplicar", { lote: "lote-demo-1" }),
      "ingesta.deshacer": await t.rpc("ingesta.deshacer", { lote: "lote-demo-1" }),
      "privacidad.estado": await t.rpc("privacidad.estado"),
      "privacidad.fijar": await t.rpc("privacidad.fijar", { modo: "air-gapped" }),
      "accesos.listar": await t.rpc("accesos.listar"),
      "informe.aepd": await t.rpc("informe.aepd"),
      "conectar.detectar": await t.rpc("conectar.detectar"),
      "conectar.aplicar": await t.rpc("conectar.aplicar", { clientes: ["cursor"] }),
      "conectar.restaurar": await t.rpc("conectar.restaurar", { respaldo: "respaldo-demo-1" }),
      "salud.resumen": await t.rpc("salud.resumen"),
      "examen.ejecutar": await t.rpc("examen.ejecutar"),
      "cliente.borrar": await t.rpc("cliente.borrar", { cliente: "codex", simular: true }),
    };
    for (const metodo of METODOS) {
      for (const campo of esquema["x-metodos"][metodo].result.required) {
        expect(respuestas[metodo], metodo).toHaveProperty(campo);
      }
    }
  });

  it("mantiene los adaptadores anteriores y dos sesiones demo aisladas", async () => {
    const a = crearCliente(crearTransporteFalso());
    const b = crearCliente(crearTransporteFalso());
    const notas = await a.notas.listar();
    expect(notas[0]?.titulo).toBe("Proveedor de fibra");
    expect(await a.notas.leer(notas[0]?.ruta ?? "")).toMatch(/^# Proveedor de fibra/);
    expect(await a.bandeja.listar()).toHaveLength(3);
    expect(await a.rpc("bandeja.listar")).toEqual(await b.rpc("bandeja.listar"));
    await a.bandeja.aprobar({ id: "q-001" });
    expect(await a.bandeja.listar()).toHaveLength(2);
    expect(await b.bandeja.listar()).toHaveLength(3);
  });

  it("preserva un conflicto de revisión, la idempotencia y una cadena de sustitución", async () => {
    const cliente = crearCliente(crearTransporteFalso());
    const datos = { ruta: "nueva.md", contenido: "\uFEFFnota\r\n" };
    const { etag } = await cliente.notas.crear(datos);
    await expect(cliente.notas.crear(datos)).rejects.toMatchObject({ codigo: "YA_EXISTE" });
    await expect(cliente.notas.escribir({ ...datos, contenido: "perdida", etag_base: ETAG })).rejects.toMatchObject({ codigo: "CONFLICTO" });
    expect(await cliente.notas.leer({ ruta: datos.ruta })).toEqual({ ...datos, etag });
    const nueva = { titulo: "Decisión", decision: "Texto", clave: "op-1" };
    const { id } = await cliente.decisiones.decidir(nueva);
    await expect(cliente.decisiones.decidir(nueva)).resolves.toMatchObject({ id, reutilizada: true });
    const reemplazo = await cliente.decisiones.sustituir({ titulo: "Otra", decision: "Cambio", sustituye: id });
    expect(await cliente.decisiones.listar()).toEqual(expect.arrayContaining([
      expect.objectContaining({ id, estado: "sustituida", sustituida_por: reemplazo.id }),
      expect.objectContaining({ id: reemplazo.id, estado: "vigente", sustituye: id }),
    ]));
  });

  it("adapta las llamadas posicionales de Notas y Bandeja sin añadir parámetros al contrato", async () => {
    const cliente = crearCliente(crearTransporteFalso());
    const ruta = "notas/nueva.md";
    const { etag } = await cliente.notas.crear(ruta, "original");
    await cliente.notas.escribir(ruta, "editada", etag);
    expect(await cliente.notas.leer(ruta)).toBe("editada");
    expect(await cliente.ingesta.analizar("/demo/conversacion.txt")).toMatchObject({ mensajes: 3 });
    expect(await cliente.ingesta.preparar("/demo/conversacion.txt", "sin-llm")).toMatchObject({ lotes: ["lote-demo-1"] });
    await expect(cliente.ingesta.aplicar("lote-demo-1")).resolves.toMatchObject({ nuevos: 1 });
    await expect(cliente.ingesta.deshacer("lote-demo-1")).resolves.toMatchObject({ restauradas: ["notas/importada-lote-demo-1.md"] });
    await expect(cliente.bandeja.aprobar("q-001", "texto modificado"))
      .rejects.toMatchObject({ codigo: "NO_DISPONIBLE" });
    await expect(cliente.bandeja.aprobar("q-001")).resolves.toMatchObject({ id: "q-001", confirmada: true });
    await expect(cliente.bandeja.rechazar("notas/entrega.md", "Fuera de alcance")).resolves.toEqual({ rechazada: true });
  });

  it("simula el borrado y exige el identificador antes de emitir su SHA-256", async () => {
    const cliente = crearCliente(crearTransporteFalso());
    const id = "codex";
    const simulacion = await cliente.cliente.borrar({ cliente: id, simular: true });
    expect(simulacion.inventario).toMatchObject({ decisiones: ["q-001"] });
    await expect(cliente.cliente.borrar({ cliente: id, simular: false, confirmar: "cursor" }))
      .rejects.toMatchObject({ codigo: "CONFIRMACION_NECESARIA" });
    expect(await cliente.bandeja.listar()).toHaveLength(3);
    const resultado = await cliente.cliente.borrar({ cliente: id, simular: false, confirmar: id });
    expect(resultado.certificado_datos?.huella_sha256).toMatch(/^[a-f0-9]{64}$/);
    expect(await cliente.bandeja.listar()).toHaveLength(2);
  });

  it("respeta las capacidades anunciadas y cachea sistema.info", async () => {
    const base: Transporte = crearTransporteFalso({ metodos: ["sistema.info", "notas.listar"] });
    const rpc = vi.spyOn(base, "rpc");
    const cliente = crearCliente(base);
    expect((await cliente.info()).metodos_disponibles).toEqual(["sistema.info", "notas.listar"]);
    await cliente.info();
    expect(rpc).toHaveBeenCalledTimes(1);
    await expect(cliente.rpc("bandeja.listar")).rejects.toMatchObject({ codigo: "NO_DISPONIBLE" });
  });
});
