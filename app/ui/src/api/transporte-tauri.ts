import { ErrorApp, type Transporte } from "./tipos";

declare global {
  interface Window {
    __TAURI_INTERNALS__?: {
      invoke: (comando: string, argumentos?: Record<string, unknown>) => Promise<unknown>;
    };
  }
}

export function crearTransporteTauri(): Transporte {
  return {
    nombre: "tauri",
    async rpc(metodo, parametros = {}) {
      const internos = window.__TAURI_INTERNALS__;
      if (!internos) {
        throw new ErrorApp("NO_DISPONIBLE", "Esta ventana no está dentro de la app.");
      }
      try {
        return await internos.invoke("rpc", { metodo, parametros });
      } catch (error) {
        if (typeof error === "object" && error !== null) {
          const datos = "datos" in error ? error.datos : undefined;
          const codigo = typeof datos === "object" && datos !== null && "codigo" in datos && typeof datos.codigo === "string"
            ? datos.codigo
            : "codigo" in error && error.codigo === -32601 ? "METODO_NO_PERMITIDO" : "ERROR";
          const mensaje = "mensaje" in error && typeof error.mensaje === "string" ? error.mensaje : codigo;
          throw new ErrorApp(codigo, mensaje);
        }
        throw new ErrorApp("ERROR", typeof error === "string" ? error : "Falló la comunicación con la app.");
      }
    },
  };
}
