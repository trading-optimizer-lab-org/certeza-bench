import { execFile, spawn, type ChildProcess } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, readFile, rm } from "node:fs/promises";
import { createServer, type AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";

const ejecutar = promisify(execFile);
// Python con certeza-server instalado. Por defecto, "python". Cámbialo con CERTEZA_SDK_PYTHON.
const PYTHON = process.env.CERTEZA_SDK_PYTHON ?? "python";

export interface ServidorReal {
  url: string;
  claveEscritura: string;
  claveLectura: string;
  claveConfirmar: string;
  cerrar: () => Promise<void>;
}

/** Un puerto TCP libre en este equipo. */
export function puertoLibre(): Promise<number> {
  return new Promise((resolver, rechazar) => {
    const sonda = createServer();
    sonda.once("error", rechazar);
    sonda.listen(0, "127.0.0.1", () => {
      const { port } = sonda.address() as AddressInfo;
      sonda.close(() => resolver(port));
    });
  });
}

// Quita las variables del equipo que cambian el comportamiento de certeza y fija un entorno aislado.
// PYTHONSAFEPATH evita que el directorio actual sustituya módulos del paquete.
function entornoAislado(hogar: string): NodeJS.ProcessEnv {
  const entorno: NodeJS.ProcessEnv = {};
  for (const [clave, valor] of Object.entries(process.env)) {
    if (!/^(CERTEZA|MEM|PYTHONPATH)/.test(clave)) entorno[clave] = valor;
  }
  return {
    ...entorno,
    HOME: hogar,
    USERPROFILE: hogar,
    CERTEZA_PROYECTOS: join(hogar, "proyectos.json"),
    MEM_NO_LOCAL_ONNX: "1",
    MEM_NO_SEMANTIC: "1",
    MEM_NO_WORKER: "1",
    MEM_NO_AUTO_SYNC: "1",
    MEM_NO_LOG: "1",
    PYTHONSAFEPATH: "1",
    PYTHONUTF8: "1",
  };
}

async function esperarSalud(url: string, proceso: ChildProcess, salida: () => string): Promise<void> {
  for (let intento = 0; intento < 150; intento++) {
    if (proceso.exitCode !== null) throw new Error(`certeza-server se cerró al arrancar:\n${salida()}`);
    try {
      if ((await fetch(`${url}/salud`)).ok) return;
    } catch {
      // Todavía no escucha: se reintenta.
    }
    await new Promise((resolver) => setTimeout(resolver, 200));
  }
  throw new Error("certeza-server no respondió en 30 segundos");
}

// certeza-server usa procesos hijos para cada espacio: hay que parar el árbol entero, o en Windows
// el hijo retiene la base y el pipe de errores y la prueba no termina.
async function terminarArbol(proceso: ChildProcess): Promise<void> {
  proceso.stderr?.destroy();
  if (proceso.exitCode !== null || proceso.signalCode !== null || proceso.pid === undefined) {
    proceso.unref();
    return;
  }
  const salida = once(proceso, "exit");
  if (process.platform === "win32") {
    try {
      await ejecutar("taskkill", ["/PID", String(proceso.pid), "/T", "/F"]);
    } catch {
      // Ya pudo haber terminado antes de taskkill.
    }
    await salida;
  } else {
    try {
      process.kill(-proceso.pid, "SIGTERM");
    } catch {
      proceso.unref();
      return;
    }
    let temporizador: ReturnType<typeof setTimeout> | undefined;
    const forzar = new Promise<void>((resolver) => {
      temporizador = setTimeout(() => {
        try {
          if (proceso.pid !== undefined) process.kill(-proceso.pid, "SIGKILL");
        } catch {
          // Ya terminó.
        }
        resolver();
      }, 1500);
      temporizador.unref();
    });
    await Promise.race([salida, forzar]);
    if (temporizador) clearTimeout(temporizador);
  }
  proceso.unref();
}

/**
 * Crea un espacio con una clave de escritura, otra de lectura y otra de confirmar en una carpeta temporal,
 * y arranca certeza-server real en un puerto libre. `cerrar` lo para y borra la carpeta.
 */
export async function arrancarServidor(): Promise<ServidorReal> {
  const raiz = await mkdtemp(join(tmpdir(), "certeza-sdk-"));
  const hogar = join(raiz, "hogar");
  const datos = join(raiz, "datos");
  await mkdir(hogar);
  const entorno = entornoAislado(hogar);

  const cli = async (args: string[]): Promise<string> => {
    const { stdout } = await ejecutar(PYTHON, ["-m", "certeza_server", "--datos", datos, ...args], {
      cwd: raiz,
      env: entorno,
    });
    return stdout;
  };
  const espacio = (await cli(["espacio", "crear", "--nombre", "SDK"])).trim();
  const archivoEscritura = join(raiz, "escritura.txt");
  const archivoLectura = join(raiz, "lectura.txt");
  const archivoConfirmar = join(raiz, "confirmar.txt");
  await cli(["clave", "crear", "--espacio", espacio, "--permiso", "escritura", "--archivo", archivoEscritura]);
  await cli(["clave", "crear", "--espacio", espacio, "--permiso", "lectura", "--archivo", archivoLectura]);
  await cli(["clave", "crear", "--espacio", espacio, "--permiso", "confirmar", "--archivo", archivoConfirmar]);
  const claveEscritura = (await readFile(archivoEscritura, "utf8")).trim();
  const claveLectura = (await readFile(archivoLectura, "utf8")).trim();
  const claveConfirmar = (await readFile(archivoConfirmar, "utf8")).trim();

  const puerto = await puertoLibre();
  const url = `http://127.0.0.1:${puerto}`;
  let salida = "";
  const proceso = spawn(
    PYTHON,
    ["-m", "certeza_server", "--datos", datos, "servir", "--host", "127.0.0.1", "--puerto", String(puerto), "--procesos", "1"],
    // En Linux, detached crea un grupo de procesos propio para poder pararlo entero.
    { cwd: raiz, env: entorno, stdio: ["ignore", "ignore", "pipe"], detached: process.platform !== "win32" },
  );
  proceso.stderr?.on("data", (trozo: Buffer) => {
    salida = (salida + trozo.toString()).slice(-4000);
  });
  try {
    await esperarSalud(url, proceso, () => salida);
  } catch (error) {
    await terminarArbol(proceso);
    throw error;
  }

  return {
    url,
    claveEscritura,
    claveLectura,
    claveConfirmar,
    cerrar: async () => {
      await terminarArbol(proceso);
      await rm(raiz, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
    },
  };
}
