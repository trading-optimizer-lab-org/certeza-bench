// Lector ligero del frontmatter YAML. Solo lee: nunca devuelve texto para reescribir la nota.
export type ValorPropiedad = string | string[];

export interface Propiedad {
  clave: string;
  valor: ValorPropiedad;
}

const APERTURA = /^﻿?---[ \t]*(\r\n|\n|\r)/;
const CIERRE = /^(---|\.\.\.)[ \t]*$/;
const CLAVE = /^([A-Za-z0-9_][A-Za-z0-9_ .-]*?)[ \t]*:(?:[ \t]+(.*))?$/;
const ELEMENTO = /^[ \t]+-[ \t]+(.*)$|^-[ \t]+(.*)$/;

function limpiar(valor: string): string {
  let v = valor.trim();
  // Un comentario YAML empieza por " #"; dentro de comillas no cuenta.
  if (!/^["']/.test(v)) v = v.replace(/[ \t]+#.*$/, "");
  if (v.length >= 2 && ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'")))) {
    v = v.slice(1, -1);
  }
  return v;
}

function listaEnLinea(valor: string): string[] | null {
  const v = valor.trim();
  if (!v.startsWith("[") || !v.endsWith("]")) return null;
  const dentro = v.slice(1, -1).trim();
  return dentro === "" ? [] : dentro.split(",").map(limpiar).filter((x) => x !== "");
}

// Devuelve null si la nota no empieza por un bloque --- ... --- cerrado.
export function leerFrontmatter(texto: string): Propiedad[] | null {
  const inicio = APERTURA.exec(texto);
  if (!inicio) return null;
  const lineas = texto.slice(inicio[0].length).split(/\r\n|\n|\r/);
  const fin = lineas.findIndex((l) => CIERRE.test(l));
  if (fin < 0) return null;

  const propiedades: Propiedad[] = [];
  let actual: Propiedad | null = null;
  for (const linea of lineas.slice(0, fin)) {
    if (linea.trim() === "" || linea.trimStart().startsWith("#")) continue;
    const elemento = ELEMENTO.exec(linea);
    if (elemento && actual) {
      const item = limpiar(elemento[1] ?? elemento[2] ?? "");
      actual.valor = Array.isArray(actual.valor) ? [...actual.valor, item] : actual.valor === "" ? [item] : [actual.valor, item];
      continue;
    }
    const par = /^[ \t]/.test(linea) ? null : CLAVE.exec(linea);
    if (!par) continue;
    const bruto = par[2] ?? "";
    actual = { clave: par[1] ?? "", valor: listaEnLinea(bruto) ?? limpiar(bruto) };
    propiedades.push(actual);
  }
  return propiedades;
}

// Para la vista previa: el texto sin el bloque de frontmatter. No se usa para guardar.
export function cuerpoSinFrontmatter(texto: string): string {
  const inicio = APERTURA.exec(texto);
  if (!inicio) return texto;
  const resto = texto.slice(inicio[0].length);
  const cierre = /^(?:---|\.\.\.)[ \t]*(?:\r\n|\n|\r|$)/m.exec(resto);
  return cierre ? resto.slice(cierre.index + cierre[0].length) : texto;
}

export function propiedad(propiedades: Propiedad[] | null, clave: string): ValorPropiedad | undefined {
  return propiedades?.find((p) => p.clave.toLowerCase() === clave.toLowerCase())?.valor;
}
