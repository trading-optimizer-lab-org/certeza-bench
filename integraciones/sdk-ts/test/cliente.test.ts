import assert from "node:assert/strict";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, describe, it } from "node:test";
import { AccesoDenegadoError, CertezaCliente, CertezaError, ConflictoVersionError } from "../src/index.js";
import { arrancarServidor, puertoLibre, type ServidorReal } from "./servidor-real.js";

const texto = (bytes: Uint8Array): string => new TextDecoder().decode(bytes);
// Lo que guarda una clave de escritura (un agente) entra siempre en cuarentena.
const enCuarentena = (cuerpo: string): string => `---\nconfianza: cuarentena\n---\n\n${cuerpo}`;
const prohibido = (error: unknown): boolean =>
  error instanceof AccesoDenegadoError && error.status === 403 && error.codigo === "FORBIDDEN";

describe("CertezaCliente contra certeza-server real", () => {
  let servidor: ServidorReal | undefined;
  let url = "";
  let escritor: CertezaCliente;
  let lector: CertezaCliente;
  let revisor: CertezaCliente;

  before(async () => {
    servidor = await arrancarServidor();
    url = servidor.url;
    escritor = new CertezaCliente({ url, clave: servidor.claveEscritura });
    lector = new CertezaCliente({ url, clave: servidor.claveLectura });
    revisor = new CertezaCliente({ url, clave: servidor.claveConfirmar });
  });

  after(async () => {
    await servidor?.cerrar();
  });

  it("salud responde con la versión del servidor", async () => {
    const salud = await lector.salud();
    assert.equal(salud.ok, true);
    assert.equal(typeof salud.version, "string");
  });

  it("guarda una nota, la lista y la lee con su ETag", async () => {
    const contenido = "Proveedor de fibra: Acme. Plazo de pago: 30 dias.";
    const guardada = await escritor.guardarNota("notas/proveedor.md", contenido);
    assert.match(guardada.etag, /^"sha256:[0-9a-f]{64}"$/);
    const nota = (await lector.listarNotas()).find((n) => n.ruta === "notas/proveedor.md");
    assert.equal(nota?.etag, guardada.etag);
    const leida = await lector.leerNota("notas/proveedor.md");
    assert.equal(texto(leida.datos), enCuarentena(contenido));
    assert.equal(leida.etag, guardada.etag);
    assert.ok((await lector.cuarentena()).notas.some((n) => n.ruta === "notas/proveedor.md"));
  });

  it("ask encuentra la nota guardada", async () => {
    const respuesta = await lector.ask("proveedor de fibra");
    assert.equal(respuesta.estado, "respuesta");
    assert.ok(respuesta.ids.length > 0);
    assert.match(respuesta.texto, /Acme/);
  });

  it("decide entra en cuarentena y confirmar la saca", async () => {
    const nueva = await escritor.decide({
      titulo: "Almacen frio",
      decision: "El almacen frio usa el codigo ZETA-512.",
      motivo: "Prueba del SDK",
    });
    assert.equal(nueva.confianza, "cuarentena");
    assert.equal(nueva.reutilizada, false);

    const bandeja = await lector.cuarentena();
    assert.ok(bandeja.decisiones.some((d) => d.id === nueva.id && d.estado === "cuarentena"));
    assert.match((await lector.ask("almacen frio ZETA-512")).texto, /CUARENTENA/);

    // La clave que escribe nunca confirma: hace falta la de la persona que revisa.
    await assert.rejects(escritor.confirmar({ id: nueva.id }), prohibido);
    const confirmada = await revisor.confirmar({ id: nueva.id });
    assert.equal(confirmada.confirmada, true);
    const decisionFinal = (await lector.decisiones()).find((d) => d.id === nueva.id);
    assert.equal(decisionFinal?.confianza, "verificada");
    assert.equal(decisionFinal?.estado, "vigente");
    assert.ok(!(await lector.cuarentena()).decisiones.some((d) => d.id === nueva.id));
  });

  it("confirmar saca una nota de la cuarentena", async () => {
    await escritor.guardarNota("notas/pendiente.md", "---\nconfianza: cuarentena\n---\nTope mensual pendiente de revisar.\n");
    assert.ok((await lector.cuarentena()).notas.some((n) => n.ruta === "notas/pendiente.md"));

    await assert.rejects(escritor.confirmar({ ruta: "notas/pendiente.md" }), prohibido);
    const confirmada = await revisor.confirmar({ ruta: "notas/pendiente.md" });
    assert.equal(confirmada.confirmada, true);
    assert.ok(!(await lector.cuarentena()).notas.some((n) => n.ruta === "notas/pendiente.md"));
  });

  it("If-Match con una revisión antigua da 412 y no toca el archivo", async () => {
    const v1 = await escritor.guardarNota("notas/revision.md", "version uno");
    const v2 = await escritor.guardarNota("notas/revision.md", "version dos", { ifMatch: v1.etag });
    await assert.rejects(
      escritor.guardarNota("notas/revision.md", "version tres", { ifMatch: v1.etag }),
      (error: unknown) =>
        error instanceof ConflictoVersionError && error.status === 412 && error.codigo === "REVISION_CONFLICT",
    );
    const leida = await lector.leerNota("notas/revision.md");
    assert.equal(texto(leida.datos), enCuarentena("version dos"));
    assert.equal(leida.etag, v2.etag);
  });

  it("If-Match con asterisco vale si el archivo existe, y borrar con un ETag antiguo da 412", async () => {
    const actual = await escritor.guardarNota("notas/revision.md", "version cuatro", { ifMatch: "*" });
    await assert.rejects(
      escritor.borrarNota("notas/revision.md", { ifMatch: `"sha256:${"0".repeat(64)}"` }),
      ConflictoVersionError,
    );
    await escritor.borrarNota("notas/revision.md", { ifMatch: actual.etag });
    await assert.rejects(
      lector.leerNota("notas/revision.md"),
      (error: unknown) => error instanceof CertezaError && error.status === 404,
    );
  });

  it("una clave de solo lectura no puede escribir (403)", async () => {
    await assert.rejects(
      lector.guardarNota("notas/intento.md", "no debe guardarse"),
      (error: unknown) =>
        error instanceof AccesoDenegadoError && error.status === 403 && error.codigo === "FORBIDDEN",
    );
  });

  it("una clave que no existe da 401", async () => {
    const intruso = new CertezaCliente({ url, clave: "cz_0000000000000000_claveinventada" });
    await assert.rejects(
      intruso.ask("proveedor"),
      (error: unknown) =>
        error instanceof AccesoDenegadoError && error.status === 401 && error.codigo === "UNAUTHORIZED",
    );
  });

  // Va al final: importar sustituye todo el espacio.
  it("exportar e importar respetan el ETag del espacio", async () => {
    const copia = await escritor.exportar();
    assert.deepEqual([copia.datos[0], copia.datos[1]], [0x1f, 0x8b]);
    await escritor.guardarNota("notas/posterior.md", "Nota posterior a la copia.");

    await assert.rejects(escritor.importar(copia.datos, { ifMatch: copia.etag }), ConflictoVersionError);

    const actual = await escritor.exportar();
    const restaurado = await escritor.importar(copia.datos, { ifMatch: actual.etag });
    assert.equal(restaurado.etag, copia.etag);
    await assert.rejects(
      lector.leerNota("notas/posterior.md"),
      (error: unknown) => error instanceof CertezaError && error.status === 404,
    );
  });
});

describe("errores de conexión", () => {
  it("un servidor que no contesta da TIMEOUT", async () => {
    const mudo = createServer(() => undefined);
    await new Promise<void>((resolver) => mudo.listen(0, "127.0.0.1", () => resolver()));
    const { port } = mudo.address() as AddressInfo;
    const cliente = new CertezaCliente({
      url: `http://127.0.0.1:${port}`,
      clave: "cz_0000000000000000_claveinventada",
      tiempoMs: 300,
    });
    try {
      await assert.rejects(
        cliente.salud(),
        (error: unknown) => error instanceof CertezaError && error.codigo === "TIMEOUT" && error.status === 0,
      );
    } finally {
      mudo.closeAllConnections();
      mudo.close();
    }
  });

  it("un puerto sin servidor da RED", async () => {
    const cliente = new CertezaCliente({
      url: `http://127.0.0.1:${await puertoLibre()}`,
      clave: "cz_0000000000000000_claveinventada",
    });
    await assert.rejects(
      cliente.salud(),
      (error: unknown) => error instanceof CertezaError && error.codigo === "RED" && error.status === 0,
    );
  });
});
