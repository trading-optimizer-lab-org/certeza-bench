/**
 * Error de certeza-server o de la conexión. `status` es 0 cuando no hubo respuesta HTTP
 * (tiempo agotado o red caída). `codigo` es el código que devuelve el servidor, por ejemplo
 * "NOT_FOUND" o "REVISION_CONFLICT".
 */
export class CertezaError extends Error {
  readonly status: number;
  readonly codigo: string;

  constructor(status: number, codigo: string, mensaje: string) {
    super(mensaje);
    this.name = "CertezaError";
    this.status = status;
    this.codigo = codigo;
  }
}

/**
 * 412: el archivo o el espacio cambió desde que se leyó (If-Match no coincide).
 * Hay que volver a leer, rehacer el cambio y reintentar.
 */
export class ConflictoVersionError extends CertezaError {
  constructor(mensaje: string) {
    super(412, "REVISION_CONFLICT", mensaje);
    this.name = "ConflictoVersionError";
  }
}

/** 401 si la clave no es válida o falta. 403 si la clave no tiene permiso (por ejemplo, de solo lectura). */
export class AccesoDenegadoError extends CertezaError {
  constructor(status: 401 | 403, codigo: string, mensaje: string) {
    super(status, codigo, mensaje);
    this.name = "AccesoDenegadoError";
  }
}
