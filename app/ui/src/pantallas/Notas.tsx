import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type DragEvent, type MouseEvent } from "react";
import type { Cliente } from "../api/cliente";
import type { Decision, Nota } from "../api/tipos";
import { textos, type Textos } from "../i18n";
import { EditorMarkdown } from "../editor/EditorMarkdown";
import { cuerpoSinFrontmatter, leerFrontmatter, propiedad, type Propiedad } from "../editor/propiedades";
import { enlazaA, nombreNota, resolverWikilink } from "../editor/wikilinks";
import { markdownSeguro } from "../seguridad/markdown";

// Métodos del contrato (app/contrato/app-rpc.schema.json) que el Cliente aún no trae. La pantalla los usa si el
// cliente los ofrece y sistema.info los anuncia; si no, los oculta.
export interface Guardado {
  ruta: string;
  etag: string;
}

export interface EscrituraNotas {
  escribir(ruta: string, contenido: string, etagBase: string): Promise<Guardado>;
  crear(ruta: string, contenido: string): Promise<Guardado>;
}

export type ModoIngesta = "sin-llm" | "agente";

export interface Ingesta {
  analizar(archivo: string): Promise<Record<string, unknown>>;
  preparar(archivo: string, modo: ModoIngesta): Promise<Record<string, unknown>>;
  aplicar(lote: string): Promise<Record<string, unknown>>;
  deshacer(lote: string): Promise<Record<string, unknown>>;
}

export type ClienteNotas = Cliente & {
  notas: Cliente["notas"] & Partial<EscrituraNotas>;
  ingesta?: Partial<Ingesta>;
};

interface Props {
  cliente: Cliente;
  t: Textos;
}

const ES = {
  listaNotas: "Lista de notas",
  filtrar: "Filtrar notas",
  nueva: "Nueva nota",
  nuevaRuta: "Ruta de la nota nueva",
  crear: "Crear",
  cancelar: "Cancelar",
  yaExiste: "Ya hay una nota con esa ruta.",
  buscarArchivo: "Buscar archivo",
  anadirArchivos: "Añadir archivos",
  revisar: "[REVISAR]",
  cuarentena: "cuarentena",
  vistaPrevia: "Vista previa segura",
  editar: "Editar",
  modoVista: "Modo de vista",
  editorEtiqueta: "Texto fuente de la nota",
  guardar: "Guardar",
  guardado: "Guardado",
  pendiente: "Cambios sin guardar",
  guardando: "Guardando...",
  errorGuardar: "No se pudo guardar. Tus cambios siguen aquí.",
  soloLectura: "Esta memoria todavía no permite guardar desde la app.",
  conflicto: "Alguien cambió esta nota fuera de la app mientras la editabas. No se ha guardado nada.",
  verDiferencias: "Ver diferencias",
  quedarmeFuera: "Quedarme con lo de fuera",
  guardarCopia: "Guardar el mío como copia",
  diferenciasTitulo: "Diferencias: - lo de fuera, + lo tuyo",
  copiaGuardada: (ruta: string) => `Tu versión se guardó como ${ruta}.`,
  enlaceRoto: (destino: string) => `No hay ninguna nota que se llame "${destino}".`,
  resolverPrimero: "Resuelve el conflicto antes de cambiar de nota.",
  propiedades: "Propiedades",
  sinPropiedades: "Esta nota no tiene propiedades.",
  entrantes: "Enlaces entrantes",
  sinEntrantes: "Ninguna nota enlaza aquí.",
  decisionesCitan: "Decisiones que citan esta nota",
  sinDecisiones: "Ninguna decisión cita esta nota.",
  ingestaTitulo: "Añadir archivos a la memoria",
  soltar: "Suelta aquí un archivo exportado (chat, correo, notas)",
  rutaArchivo: "Ruta completa del archivo",
  sinRuta: "El navegador no da la ruta completa del archivo. Escríbela abajo.",
  analizar: "Analizar",
  analizando: "Analizando...",
  vistaPreviaIngesta: "Vista previa (todavía no se ha escrito nada)",
  comoProcesar: "Cómo procesarlo",
  sinIa: "Sin IA (transcripción)",
  sinIaAyuda: "Copia los mensajes tal cual. No sale nada del equipo.",
  iaConectada: "Que lo procese mi IA conectada",
  iaConectadaAyuda: "Deja los lotes preparados para la IA que ya usas. Lo que proponga irá a la Bandeja.",
  claveApi: "Clave de API propia",
  claveApiAyuda: "Aún no está disponible en esta versión.",
  aplicar: "Aplicar",
  aplicando: "Aplicando...",
  aplicado: (n: number) => `Aplicado: ${n} lote(s). Puedes deshacerlo.`,
  preparado: (n: number) => `Preparado: ${n} lote(s) esperan a tu IA conectada.`,
  deshacer: "Deshacer",
  deshecho: "Deshecho. La memoria vuelve a estar como antes.",
  errorIngesta: "No se pudo completar. No se ha cambiado nada más.",
  cerrar: "Cerrar",
  datos: {
    formato: "Formato",
    mensajes: "Mensajes",
    nuevos: "Nuevos",
    ya_vistos: "Ya vistos",
    lotes: "Lotes",
    desde: "Desde",
    hasta: "Hasta",
    sensibles: "Datos personales",
  } as Record<string, string>,
};

const EN: typeof ES = {
  listaNotas: "Notes list",
  filtrar: "Filter notes",
  nueva: "New note",
  nuevaRuta: "Path of the new note",
  crear: "Create",
  cancelar: "Cancel",
  yaExiste: "A note with that path already exists.",
  buscarArchivo: "Find file",
  anadirArchivos: "Add files",
  revisar: "[REVISAR]",
  cuarentena: "quarantine",
  vistaPrevia: "Safe preview",
  editar: "Edit",
  modoVista: "View mode",
  editorEtiqueta: "Note source text",
  guardar: "Save",
  guardado: "Saved",
  pendiente: "Unsaved changes",
  guardando: "Saving...",
  errorGuardar: "Could not save. Your changes are still here.",
  soloLectura: "This memory cannot be saved from the app yet.",
  conflicto: "Someone changed this note outside the app while you were editing. Nothing was saved.",
  verDiferencias: "Show differences",
  quedarmeFuera: "Keep the outside version",
  guardarCopia: "Save mine as a copy",
  diferenciasTitulo: "Differences: - outside, + yours",
  copiaGuardada: (ruta) => `Your version was saved as ${ruta}.`,
  enlaceRoto: (destino) => `There is no note called "${destino}".`,
  resolverPrimero: "Resolve the conflict before switching notes.",
  propiedades: "Properties",
  sinPropiedades: "This note has no properties.",
  entrantes: "Incoming links",
  sinEntrantes: "No note links here.",
  decisionesCitan: "Decisions that cite this note",
  sinDecisiones: "No decision cites this note.",
  ingestaTitulo: "Add files to the memory",
  soltar: "Drop an exported file here (chat, email, notes)",
  rutaArchivo: "Full path of the file",
  sinRuta: "The browser does not give the full path. Type it below.",
  analizar: "Analyze",
  analizando: "Analyzing...",
  vistaPreviaIngesta: "Preview (nothing has been written yet)",
  comoProcesar: "How to process it",
  sinIa: "No AI (transcription)",
  sinIaAyuda: "Copies the messages as they are. Nothing leaves the computer.",
  iaConectada: "Let my connected AI process it",
  iaConectadaAyuda: "Leaves the batches ready for the AI you already use. Its proposals go to the Inbox.",
  claveApi: "My own API key",
  claveApiAyuda: "Not available in this version yet.",
  aplicar: "Apply",
  aplicando: "Applying...",
  aplicado: (n) => `Applied: ${n} batch(es). You can undo it.`,
  preparado: (n) => `Prepared: ${n} batch(es) are waiting for your connected AI.`,
  deshacer: "Undo",
  deshecho: "Undone. The memory is back as it was.",
  errorIngesta: "Could not finish. Nothing else was changed.",
  cerrar: "Close",
  datos: {
    formato: "Format",
    mensajes: "Messages",
    nuevos: "New",
    ya_vistos: "Already seen",
    lotes: "Batches",
    desde: "From",
    hasta: "To",
    sensibles: "Personal data",
  },
};

type TextosNotas = typeof ES;

interface Abierta {
  nota: Nota;
  contenido: string;
  etag: string | null;
}

type EstadoGuardado = "guardado" | "pendiente" | "guardando" | "error";

interface Conflicto {
  fuera: string | null;
  etag: string | null;
}

function codigo(error: unknown): string | undefined {
  return (error as { codigo?: string } | null)?.codigo;
}

function rutaCopia(ruta: string, n: number): string {
  const base = ruta.replace(/\.md$/i, "");
  return `${base}-copia${n > 1 ? `-${n}` : ""}.md`;
}

type LineaDiferencia = { tipo: " " | "-" | "+"; linea: string };

// Diferencias por líneas (subsecuencia común más larga). Para notas enormes enseña las dos enteras.
export function diferencias(antes: string, despues: string): LineaDiferencia[] {
  const a = antes.split(/\r\n|\n|\r/);
  const b = despues.split(/\r\n|\n|\r/);
  const n = a.length;
  const m = b.length;
  if (n * m > 4_000_000) {
    return [...a.map((linea) => ({ tipo: "-" as const, linea })), ...b.map((linea) => ({ tipo: "+" as const, linea }))];
  }
  const tabla = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      tabla[i]![j] = a[i] === b[j] ? tabla[i + 1]![j + 1]! + 1 : Math.max(tabla[i + 1]![j]!, tabla[i]![j + 1]!);
    }
  }
  const salida: LineaDiferencia[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      salida.push({ tipo: " ", linea: a[i]! });
      i++;
      j++;
    } else if (tabla[i + 1]![j]! >= tabla[i]![j + 1]!) {
      salida.push({ tipo: "-", linea: a[i++]! });
    } else {
      salida.push({ tipo: "+", linea: b[j++]! });
    }
  }
  while (i < n) salida.push({ tipo: "-", linea: a[i++]! });
  while (j < m) salida.push({ tipo: "+", linea: b[j++]! });
  return salida;
}

const COLUMNAS: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "minmax(12rem, 1fr) minmax(0, 3fr) minmax(12rem, 1fr)",
  gap: "1rem",
  alignItems: "start",
};
const INSIGNIA: CSSProperties = { fontSize: "0.75em", marginLeft: "0.4em", padding: "0 0.3em", border: "1px solid currentColor", borderRadius: "0.3em" };
const BANDA_CONFLICTO: CSSProperties = { border: "2px solid #b45309", background: "#fff7ed", color: "#431407", padding: "0.75rem", borderRadius: "0.4rem" };
const ZONA_SOLTAR: CSSProperties = { border: "2px dashed currentColor", padding: "1.5rem", textAlign: "center", borderRadius: "0.4rem" };

export function Notas({ cliente: base, t }: Props) {
  const cliente = base as ClienteNotas;
  const l: TextosNotas = t === textos("en") ? EN : ES;

  const [notas, setNotas] = useState<Nota[] | null>(null);
  const [error, setError] = useState(false);
  const [metodos, setMetodos] = useState<string[] | null>(null);
  const [privacidad, setPrivacidad] = useState<string | null>(null);
  const [contenidos, setContenidos] = useState<Record<string, string>>({});
  const [decisiones, setDecisiones] = useState<Decision[]>([]);
  const [filtro, setFiltro] = useState("");
  const [abierta, setAbierta] = useState<Abierta | null>(null);
  const [borrador, setBorrador] = useState("");
  const [version, setVersion] = useState(0);
  const [vista, setVista] = useState<"previa" | "editar">("previa");
  const [guardado, setGuardado] = useState<EstadoGuardado>("guardado");
  const [conflicto, setConflicto] = useState<Conflicto | null>(null);
  const [verDiff, setVerDiff] = useState(false);
  const [mensaje, setMensaje] = useState<string | null>(null);
  const [creando, setCreando] = useState<string | null>(null);
  const [buscando, setBuscando] = useState(false);
  const [ingiriendo, setIngiriendo] = useState(false);

  const disponible = useCallback((metodo: string) => metodos === null || metodos.includes(metodo), [metodos]);
  const escribir = disponible("notas.escribir") ? cliente.notas.escribir : undefined;
  const crear = disponible("notas.crear") ? cliente.notas.crear : undefined;
  const ingesta = cliente.ingesta;
  const puedeIngerir =
    !!ingesta?.analizar && !!ingesta.preparar && !!ingesta.aplicar && !!ingesta.deshacer &&
    ["ingesta.analizar", "ingesta.preparar", "ingesta.aplicar", "ingesta.deshacer"].every(disponible);
  const puedeEscribir = !!escribir && abierta?.etag != null;

  useEffect(() => {
    let vivo = true;
    cliente.notas
      .listar()
      .then((lista) => {
        if (vivo) setNotas(lista);
      })
      .catch(() => {
        if (vivo) setError(true);
      });
    cliente
      .info()
      .then((info) => {
        if (!vivo) return;
        const lista = (info as { metodos?: unknown; metodos_disponibles?: unknown }).metodos ??
          (info as { metodos_disponibles?: unknown }).metodos_disponibles;
        setMetodos(Array.isArray(lista) ? lista.map(String) : null);
        const p = info.privacidad as unknown;
        setPrivacidad(typeof p === "string" ? p : ((p as { modo?: string } | null)?.modo ?? null));
      })
      .catch(() => undefined);
    cliente.decisiones
      .listar()
      .then((lista) => {
        if (vivo) setDecisiones(lista);
      })
      .catch(() => undefined);
    return () => {
      vivo = false;
    };
  }, [cliente]);

  // Texto de todas las notas, de una en una, para las insignias y los enlaces entrantes.
  useEffect(() => {
    if (!notas) return;
    let vivo = true;
    (async () => {
      for (const nota of notas) {
        try {
          const { contenido } = await cliente.notas.leer({ ruta: nota.ruta });
          if (!vivo) return;
          setContenidos((c) => (nota.ruta in c ? c : { ...c, [nota.ruta]: contenido }));
        } catch {
          // Una nota ilegible no impide ver las demás.
        }
      }
    })();
    return () => {
      vivo = false;
    };
  }, [cliente, notas]);

  // Referencias al estado más reciente para los temporizadores y los atajos.
  const actual = useRef({ abierta, borrador, conflicto, puedeEscribir });
  actual.current = { abierta, borrador, conflicto, puedeEscribir };
  const enCurso = useRef(false);

  const guardar = useCallback(async () => {
    const { abierta: a, borrador: texto, conflicto: c, puedeEscribir: puede } = actual.current;
    if (!a || !puede || !escribir || c || enCurso.current || texto === a.contenido || a.etag === null) return;
    enCurso.current = true;
    setGuardado("guardando");
    try {
      const r = await escribir(a.nota.ruta, texto, a.etag);
      setAbierta((prev) => (prev && prev.nota.ruta === a.nota.ruta ? { ...prev, contenido: texto, etag: r.etag } : prev));
      setContenidos((m) => ({ ...m, [a.nota.ruta]: texto }));
      setGuardado(actual.current.borrador === texto ? "guardado" : "pendiente");
    } catch (e) {
      if (codigo(e) === "CONFLICTO") {
        setGuardado("pendiente");
        try {
          const fuera = await cliente.notas.leer({ ruta: a.nota.ruta });
          setConflicto({ fuera: fuera.contenido, etag: fuera.etag });
        } catch {
          setConflicto({ fuera: null, etag: null });
        }
      } else {
        setGuardado("error");
      }
    } finally {
      enCurso.current = false;
    }
  }, [cliente, escribir]);

  // Autoguardado: 1,5 s sin teclear.
  useEffect(() => {
    if (!abierta || !puedeEscribir || conflicto || borrador === abierta.contenido) return;
    const temporizador = setTimeout(() => void guardar(), 1500);
    return () => clearTimeout(temporizador);
  }, [abierta, borrador, conflicto, puedeEscribir, guardar]);

  const abrir = useCallback(
    async (nota: Nota) => {
      const { abierta: a, borrador: texto, conflicto: c } = actual.current;
      if (c) {
        setMensaje(l.resolverPrimero);
        return;
      }
      if (a && texto !== a.contenido) await guardar();
      try {
        const leida = await cliente.notas.leer({ ruta: nota.ruta });
        setAbierta({ nota, contenido: leida.contenido, etag: leida.etag });
        setBorrador(leida.contenido);
        setVersion((v) => v + 1);
        setGuardado("guardado");
        setVerDiff(false);
        setMensaje(null);
      } catch {
        setError(true);
      }
    },
    [cliente, guardar, l],
  );

  const abrirEnlace = useCallback(
    (destino: string) => {
      const nota = resolverWikilink(destino, notas ?? []);
      if (nota) void abrir(nota);
      else setMensaje(l.enlaceRoto(destino));
    },
    [abrir, notas, l],
  );

  function quedarmeConLoDeFuera() {
    if (!abierta || !conflicto || conflicto.fuera === null) return;
    const fuera = conflicto.fuera;
    setAbierta({ ...abierta, contenido: fuera, etag: conflicto.etag });
    setBorrador(fuera);
    setContenidos((m) => ({ ...m, [abierta.nota.ruta]: fuera }));
    setVersion((v) => v + 1);
    setConflicto(null);
    setVerDiff(false);
    setGuardado("guardado");
  }

  async function guardarMioComoCopia() {
    if (!abierta || !conflicto || !crear) return;
    for (let n = 1; n <= 50; n++) {
      const ruta = rutaCopia(abierta.nota.ruta, n);
      try {
        await crear(ruta, borrador);
        const copia = { ruta, titulo: `${abierta.nota.titulo} (${nombreNota(ruta)})` };
        setNotas((lista) => [...(lista ?? []), copia]);
        setContenidos((m) => ({ ...m, [ruta]: borrador }));
        quedarmeConLoDeFuera();
        setMensaje(l.copiaGuardada(ruta));
        return;
      } catch (e) {
        if (codigo(e) !== "YA_EXISTE") break;
      }
    }
    setGuardado("error");
  }

  async function crearNota(rutaEscrita: string) {
    if (!crear) return;
    const limpia = rutaEscrita.trim().replace(/^\/+/, "");
    if (!limpia) return;
    const ruta = /\.md$/i.test(limpia) ? limpia : `${limpia}.md`;
    const titulo = nombreNota(ruta);
    try {
      await crear(ruta, `# ${titulo}\n`);
      const nota = { ruta, titulo };
      setNotas((lista) => [...(lista ?? []), nota]);
      setContenidos((m) => ({ ...m, [ruta]: `# ${titulo}\n` }));
      setCreando(null);
      await abrir(nota);
      setVista("editar");
    } catch (e) {
      setMensaje(codigo(e) === "YA_EXISTE" ? l.yaExiste : l.errorGuardar);
    }
  }

  // Atajos: Ctrl+S guardar, Ctrl+N nota nueva, Ctrl+P buscar archivo.
  useEffect(() => {
    function alPulsar(evento: KeyboardEvent) {
      if (!(evento.ctrlKey || evento.metaKey) || evento.altKey) return;
      const tecla = evento.key.toLowerCase();
      if (tecla === "s") {
        evento.preventDefault();
        void guardar();
      } else if (tecla === "n" && crear) {
        evento.preventDefault();
        setCreando("");
      } else if (tecla === "p") {
        evento.preventDefault();
        setBuscando(true);
      }
    }
    window.addEventListener("keydown", alPulsar);
    return () => window.removeEventListener("keydown", alPulsar);
  }, [guardar, crear]);

  const marcas = useMemo(() => {
    const salida: Record<string, { revisar: boolean; cuarentena: boolean }> = {};
    for (const nota of notas ?? []) {
      const texto = contenidos[nota.ruta] ?? "";
      const confianza = propiedad(leerFrontmatter(texto), "confianza");
      salida[nota.ruta] = {
        revisar: texto.includes("[REVISAR]") || nota.titulo.includes("[REVISAR]"),
        cuarentena:
          (nota as { confianza?: string }).confianza === "cuarentena" ||
          (typeof confianza === "string" && confianza.toLowerCase() === "cuarentena"),
      };
    }
    return salida;
  }, [notas, contenidos]);

  // Los enlaces de la vista previa no se abren: solo es lectura segura.
  function sinSaltar(evento: MouseEvent<HTMLElement>) {
    if ((evento.target as HTMLElement).closest("a")) evento.preventDefault();
  }

  if (error) return <p className="aviso">{t.errorCarga}</p>;
  if (notas === null) return <p className="aviso">{t.cargando}</p>;

  const buscado = filtro.trim().toLowerCase();
  const filtradas = notas.filter(
    (n) => n.titulo.toLowerCase().includes(buscado) || n.ruta.toLowerCase().includes(buscado),
  );
  const propiedades = abierta ? leerFrontmatter(borrador) : null;
  const entrantes = abierta
    ? notas.filter((n) => n.ruta !== abierta.nota.ruta && enlazaA(contenidos[n.ruta] ?? "", abierta.nota, notas))
    : [];
  const citan = abierta
    ? decisiones.filter((d) => {
        const texto = JSON.stringify(d);
        return texto.includes(abierta.nota.ruta) || texto.includes(`[[${nombreNota(abierta.nota.ruta)}`);
      })
    : [];

  return (
    <div style={COLUMNAS}>
      <section aria-label={l.listaNotas}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", marginBottom: "0.5rem" }}>
          {crear && (
            <button type="button" onClick={() => setCreando("")} aria-keyshortcuts="Control+N">
              {l.nueva}
            </button>
          )}
          <button type="button" onClick={() => setBuscando(true)} aria-keyshortcuts="Control+P">
            {l.buscarArchivo}
          </button>
          {puedeIngerir && (
            <button type="button" onClick={() => setIngiriendo(true)}>
              {l.anadirArchivos}
            </button>
          )}
        </div>
        {creando !== null && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void crearNota(creando);
            }}
          >
            <input
              autoFocus
              aria-label={l.nuevaRuta}
              placeholder="notas/nueva-nota.md"
              value={creando}
              onChange={(e) => setCreando(e.target.value)}
            />
            <button type="submit">{l.crear}</button>
            <button type="button" onClick={() => setCreando(null)}>
              {l.cancelar}
            </button>
          </form>
        )}
        <input type="search" aria-label={l.filtrar} placeholder={l.filtrar} value={filtro} onChange={(e) => setFiltro(e.target.value)} />
        {notas.length === 0 ? (
          <p className="vacio">{t.notasVacias}</p>
        ) : (
          <ul className="lista">
            {filtradas.map((nota) => (
              <li key={nota.ruta}>
                <button
                  type="button"
                  title={nota.ruta}
                  aria-current={abierta?.nota.ruta === nota.ruta ? "true" : undefined}
                  onClick={() => void abrir(nota)}
                >
                  {nota.titulo}
                </button>
                {marcas[nota.ruta]?.revisar && <span style={INSIGNIA}>{l.revisar}</span>}
                {marcas[nota.ruta]?.cuarentena && <span style={INSIGNIA}>{l.cuarentena}</span>}
              </li>
            ))}
          </ul>
        )}
      </section>

      <article className="lectura" onClick={sinSaltar} onAuxClick={sinSaltar}>
        {mensaje && (
          <p className="aviso" role="status">
            {mensaje}
          </p>
        )}
        {abierta ? (
          <>
            <h2>{abierta.nota.titulo}</h2>
            <div style={{ display: "flex", gap: "0.4rem", alignItems: "center", flexWrap: "wrap" }}>
              <div role="tablist" aria-label={l.modoVista}>
                <button type="button" role="tab" aria-selected={vista === "previa"} onClick={() => setVista("previa")}>
                  {l.vistaPrevia}
                </button>
                <button type="button" role="tab" aria-selected={vista === "editar"} onClick={() => setVista("editar")}>
                  {l.editar}
                </button>
              </div>
              {puedeEscribir && (
                <>
                  <button
                    type="button"
                    onClick={() => void guardar()}
                    disabled={!!conflicto || borrador === abierta.contenido}
                    aria-keyshortcuts="Control+S"
                  >
                    {l.guardar}
                  </button>
                  <span aria-live="polite">
                    {guardado === "guardando"
                      ? l.guardando
                      : guardado === "error"
                        ? l.errorGuardar
                        : borrador === abierta.contenido
                          ? l.guardado
                          : l.pendiente}
                  </span>
                </>
              )}
            </div>
            {vista === "editar" && !puedeEscribir && <p className="aviso">{l.soloLectura}</p>}

            {conflicto && (
              <div role="alert" style={BANDA_CONFLICTO}>
                <p>{l.conflicto}</p>
                <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                  <button type="button" aria-expanded={verDiff} onClick={() => setVerDiff((v) => !v)} disabled={conflicto.fuera === null}>
                    {l.verDiferencias}
                  </button>
                  <button type="button" onClick={quedarmeConLoDeFuera} disabled={conflicto.fuera === null}>
                    {l.quedarmeFuera}
                  </button>
                  <button type="button" onClick={() => void guardarMioComoCopia()} disabled={!crear || conflicto.fuera === null}>
                    {l.guardarCopia}
                  </button>
                </div>
                {verDiff && conflicto.fuera !== null && (
                  <pre aria-label={l.diferenciasTitulo} style={{ whiteSpace: "pre-wrap", maxHeight: "20rem", overflow: "auto" }}>
                    {diferencias(conflicto.fuera, borrador).map((d, i) => (
                      <div key={i} data-diferencia={d.tipo}>
                        {d.tipo === "-" ? <del>{`- ${d.linea}`}</del> : d.tipo === "+" ? <ins>{`+ ${d.linea}`}</ins> : `  ${d.linea}`}
                      </div>
                    ))}
                  </pre>
                )}
              </div>
            )}

            {vista === "editar" ? (
              <EditorMarkdown
                key={`${abierta.nota.ruta}:${version}`}
                valor={borrador}
                notas={notas}
                soloLectura={!puedeEscribir}
                etiqueta={l.editorEtiqueta}
                onCambio={(texto) => {
                  setBorrador(texto);
                  setGuardado("pendiente");
                }}
                onAbrirEnlace={abrirEnlace}
              />
            ) : (
              // HTML ya saneado por markdownSeguro, nunca el texto crudo.
              <div dangerouslySetInnerHTML={{ __html: markdownSeguro(cuerpoSinFrontmatter(borrador)) }} />
            )}
          </>
        ) : (
          <p className="vacio">{t.notaSinAbrir}</p>
        )}
      </article>

      <aside>
        {abierta && (
          <>
            <h3>{l.propiedades}</h3>
            <PanelPropiedades propiedades={propiedades} vacio={l.sinPropiedades} />
            <h3>{l.entrantes}</h3>
            {entrantes.length === 0 ? (
              <p className="vacio">{l.sinEntrantes}</p>
            ) : (
              <ul className="lista" aria-label={l.entrantes}>
                {entrantes.map((n) => (
                  <li key={n.ruta}>
                    <button type="button" onClick={() => void abrir(n)}>
                      {n.titulo}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <h3>{l.decisionesCitan}</h3>
            {citan.length === 0 ? (
              <p className="vacio">{l.sinDecisiones}</p>
            ) : (
              <ul className="lista" aria-label={l.decisionesCitan}>
                {citan.map((d) => (
                  <li key={d.id}>
                    {d.fecha}: {d.titulo}. {d.decision}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </aside>

      {buscando && (
        <BuscadorArchivo notas={notas} l={l} onElegir={(n) => { setBuscando(false); void abrir(n); }} onCerrar={() => setBuscando(false)} />
      )}
      {ingiriendo && ingesta && (
        <HojaIngesta ingesta={ingesta as Ingesta} privacidad={privacidad} l={l} onCerrar={() => setIngiriendo(false)} />
      )}
    </div>
  );
}

function PanelPropiedades({ propiedades, vacio }: { propiedades: Propiedad[] | null; vacio: string }) {
  if (!propiedades || propiedades.length === 0) return <p className="vacio">{vacio}</p>;
  return (
    <dl>
      {propiedades.map((p, i) => (
        <div key={`${p.clave}-${i}`}>
          <dt>{p.clave}</dt>
          <dd>
            {Array.isArray(p.valor) ? (
              <ul>
                {p.valor.map((v, j) => (
                  <li key={j}>{v}</li>
                ))}
              </ul>
            ) : (
              p.valor
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

interface BuscadorProps {
  notas: Nota[];
  l: TextosNotas;
  onElegir: (nota: Nota) => void;
  onCerrar: () => void;
}

function BuscadorArchivo({ notas, l, onElegir, onCerrar }: BuscadorProps) {
  const [consulta, setConsulta] = useState("");
  const buscado = consulta.trim().toLowerCase();
  const encontradas = notas.filter(
    (n) => n.ruta.toLowerCase().includes(buscado) || n.titulo.toLowerCase().includes(buscado),
  );
  return (
    <div className="superposicion">
      <div role="dialog" aria-modal="true" aria-label={l.buscarArchivo} className="buscador">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const primera = encontradas[0];
            if (primera) onElegir(primera);
          }}
        >
          <input
            autoFocus
            type="search"
            aria-label={l.buscarArchivo}
            value={consulta}
            onChange={(e) => setConsulta(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") onCerrar();
            }}
          />
        </form>
        <ul>
          {encontradas.map((n) => (
            <li key={n.ruta}>
              <button type="button" onClick={() => onElegir(n)}>
                {n.ruta}
              </button>
            </li>
          ))}
        </ul>
        <button type="button" onClick={onCerrar}>
          {l.cerrar}
        </button>
      </div>
    </div>
  );
}

interface HojaProps {
  ingesta: Ingesta;
  privacidad: string | null;
  l: TextosNotas;
  onCerrar: () => void;
}

type PasoIngesta =
  | { paso: "inicio" }
  | { paso: "analizando" }
  | { paso: "vista"; resumen: Record<string, unknown> }
  | { paso: "aplicando"; resumen: Record<string, unknown> }
  | { paso: "aplicado"; lotes: string[] }
  | { paso: "preparado"; lotes: string[] }
  | { paso: "deshecho" };

function lotesDe(resultado: Record<string, unknown>): string[] {
  const lotes = resultado.lotes;
  return Array.isArray(lotes) ? lotes.map(String) : [];
}

function HojaIngesta({ ingesta, privacidad, l, onCerrar }: HojaProps) {
  const [archivo, setArchivo] = useState("");
  const [sinRuta, setSinRuta] = useState(false);
  const [modo, setModo] = useState<ModoIngesta | "api">("sin-llm");
  const [estado, setEstado] = useState<PasoIngesta>({ paso: "inicio" });
  const [fallo, setFallo] = useState(false);
  const aireAislado = privacidad === "air-gapped";

  function alSoltar(evento: DragEvent<HTMLDivElement>) {
    evento.preventDefault();
    const elegido = evento.dataTransfer.files[0] as (File & { path?: string }) | undefined;
    if (!elegido) return;
    // La app de escritorio da la ruta completa; un navegador solo da el nombre.
    setArchivo(elegido.path ?? elegido.name);
    setSinRuta(!elegido.path);
    setEstado({ paso: "inicio" });
  }

  async function analizar() {
    setFallo(false);
    setEstado({ paso: "analizando" });
    try {
      setEstado({ paso: "vista", resumen: await ingesta.analizar(archivo.trim()) });
    } catch {
      setFallo(true);
      setEstado({ paso: "inicio" });
    }
  }

  async function aplicar(resumen: Record<string, unknown>) {
    if (modo === "api") return;
    setFallo(false);
    setEstado({ paso: "aplicando", resumen });
    try {
      const lotes = lotesDe(await ingesta.preparar(archivo.trim(), modo));
      if (modo === "agente") {
        setEstado({ paso: "preparado", lotes });
        return;
      }
      for (const lote of lotes) await ingesta.aplicar(lote);
      setEstado({ paso: "aplicado", lotes });
    } catch {
      setFallo(true);
      setEstado({ paso: "vista", resumen });
    }
  }

  async function deshacer(lotes: string[]) {
    setFallo(false);
    try {
      for (const lote of [...lotes].reverse()) await ingesta.deshacer(lote);
      setEstado({ paso: "deshecho" });
    } catch {
      setFallo(true);
    }
  }

  const resumen = estado.paso === "vista" || estado.paso === "aplicando" ? estado.resumen : null;

  return (
    <div className="superposicion">
      <div role="dialog" aria-modal="true" aria-label={l.ingestaTitulo} className="buscador">
        <h2>{l.ingestaTitulo}</h2>
        <div style={ZONA_SOLTAR} onDragOver={(e) => e.preventDefault()} onDrop={alSoltar} data-testid="zona-soltar">
          {l.soltar}
        </div>
        {sinRuta && <p className="aviso">{l.sinRuta}</p>}
        <label>
          {l.rutaArchivo}
          <input value={archivo} onChange={(e) => setArchivo(e.target.value)} />
        </label>
        <button type="button" onClick={() => void analizar()} disabled={!archivo.trim() || estado.paso === "analizando"}>
          {estado.paso === "analizando" ? l.analizando : l.analizar}
        </button>
        {fallo && (
          <p className="aviso" role="alert">
            {l.errorIngesta}
          </p>
        )}

        {resumen && (
          <>
            <h3>{l.vistaPreviaIngesta}</h3>
            <dl>
              {Object.entries(l.datos)
                .filter(([clave]) => resumen[clave] !== undefined)
                .map(([clave, nombre]) => (
                  <div key={clave}>
                    <dt>{nombre}</dt>
                    <dd>{typeof resumen[clave] === "object" ? JSON.stringify(resumen[clave]) : String(resumen[clave])}</dd>
                  </div>
                ))}
            </dl>
            <fieldset>
              <legend>{l.comoProcesar}</legend>
              <label>
                <input type="radio" name="modo-ingesta" checked={modo === "sin-llm"} onChange={() => setModo("sin-llm")} />
                {l.sinIa}
              </label>
              <p className="meta">{l.sinIaAyuda}</p>
              <label>
                <input type="radio" name="modo-ingesta" checked={modo === "agente"} onChange={() => setModo("agente")} />
                {l.iaConectada}
              </label>
              <p className="meta">{l.iaConectadaAyuda}</p>
              {!aireAislado && (
                <>
                  <label>
                    <input type="radio" name="modo-ingesta" disabled checked={modo === "api"} onChange={() => setModo("api")} />
                    {l.claveApi}
                  </label>
                  <p className="meta">{l.claveApiAyuda}</p>
                </>
              )}
            </fieldset>
            <button type="button" onClick={() => void aplicar(resumen)} disabled={estado.paso === "aplicando" || modo === "api"}>
              {estado.paso === "aplicando" ? l.aplicando : l.aplicar}
            </button>
          </>
        )}

        {estado.paso === "aplicado" && (
          <>
            <p role="status">{l.aplicado(estado.lotes.length)}</p>
            <button type="button" onClick={() => void deshacer(estado.lotes)}>
              {l.deshacer}
            </button>
          </>
        )}
        {estado.paso === "preparado" && <p role="status">{l.preparado(estado.lotes.length)}</p>}
        {estado.paso === "deshecho" && <p role="status">{l.deshecho}</p>}

        <button type="button" onClick={onCerrar}>
          {l.cerrar}
        </button>
      </div>
    </div>
  );
}
