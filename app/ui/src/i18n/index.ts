import { en } from "./en";
import { es, type Textos } from "./es";
import type { Idioma } from "./vocabulario";

export { termino, VOCABULARIO, type ClaveVocabulario, type Idioma, type Modo } from "./vocabulario";
export type { Textos };

export function textos(idioma: Idioma): Textos {
  return idioma === "en" ? en : es;
}
