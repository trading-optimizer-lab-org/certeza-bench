// Aislamiento de Tauri: toda llamada de la interfaz pasa por aqui antes de llegar a Rust.
// Solo pasan las ordenes de la lista cerrada. Lo demas se convierte en una llamada rpc
// con un metodo que Rust siempre rechaza, para que la interfaz reciba un error y no se cuelgue.
'use strict'

const ORDENES_PERMITIDAS = Object.freeze([
  'rpc',
  'abrir_enlace_externo',
  'seleccionar_carpeta',
  'listar_proyectos',
  'abrir_proyecto',
  // Necesarias para escuchar el evento memoria-cambio del vigilante.
  'plugin:event|listen',
  'plugin:event|unlisten'
])

const METODO_RECHAZADO = 'orden.rechazada'

function esObjetoPlano (valor) {
  return typeof valor === 'object' && valor !== null && !Array.isArray(valor)
}

function rechazar (datos) {
  return {
    cmd: 'rpc',
    callback: datos.callback,
    error: datos.error,
    options: datos.options,
    payload: { metodo: METODO_RECHAZADO, parametros: {} }
  }
}

function valida (datos) {
  if (!esObjetoPlano(datos) || !ORDENES_PERMITIDAS.includes(datos.cmd)) return false
  const carga = datos.payload
  if (datos.cmd === 'rpc') {
    return esObjetoPlano(carga) && typeof carga.metodo === 'string' &&
      (carga.parametros === undefined || carga.parametros === null || esObjetoPlano(carga.parametros))
  }
  if (datos.cmd === 'abrir_enlace_externo') {
    return esObjetoPlano(carga) && typeof carga.url === 'string' && /^https?:\/\//i.test(carga.url)
  }
  if (datos.cmd === 'abrir_proyecto') {
    return esObjetoPlano(carga) && typeof carga.ruta === 'string' && carga.ruta.length > 0
  }
  return true
}

window.__TAURI_ISOLATION_HOOK__ = (datos) => (valida(datos) ? datos : rechazar(datos))
