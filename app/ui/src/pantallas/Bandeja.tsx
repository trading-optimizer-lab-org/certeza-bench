import { useCallback, useEffect, useRef, useState } from "react";
import type { Cliente } from "../api/cliente";
import type { ElementoBandeja } from "../api/tipos";
import { textos, type Textos } from "../i18n";
import { Icono } from "../iconos";
import "./Bandeja.css";

// bandeja.aprobar y bandeja.rechazar son del contrato (app/contrato/app-rpc.schema.json) y el Cliente aún no los
// trae. La pantalla los usa si el cliente los ofrece y sistema.info los anuncia; si no, solo deja consultar.
export interface RevisionBandeja {
  // textoEditado: "Editar y aprobar" manda el texto corregido junto con la aprobación.
  aprobar(id: string, textoEditado?: string): Promise<unknown>;
  rechazar(id: string, motivo?: string): Promise<unknown>;
}

export type ElementoRevisable = ElementoBandeja & {
  lote?: string;
  extracto?: string;
  frase?: string;
};

export type ClienteBandeja = Cliente & { bandeja: Cliente["bandeja"] & Partial<RevisionBandeja> };

interface Props {
  cliente: Cliente;
  t: Textos;
  onPendientes?: (total: number) => void;
}

const ES = {
  lista: "Elementos pendientes de revisar",
  ayuda: "Atajos: A aprobar, E editar y aprobar, R rechazar, J siguiente, K anterior.",
  soloConsulta: "Esta memoria todavía no permite aprobar ni rechazar desde la app.",
  aprobar: "Aprobar",
  editarAprobar: "Editar y aprobar",
  rechazar: "Rechazar",
  papelera: "Lo rechazado pasa 30 días en la papelera de la bandeja y luego se borra.",
  textoEditado: "Texto corregido",
  guardarAprobar: "Aprobar con este texto",
  cancelar: "Cancelar",
  aprobado: "Aprobado.",
  rechazado: "Rechazado. Queda 30 días en la papelera de la bandeja.",
  error: "No se pudo completar. El elemento sigue en la bandeja.",
  lote: (lote: string) => `Lote de ingesta ${lote}`,
  aprobarLote: (n: number) => `Aprobar las ${n} propuestas de este lote`,
  confirmarLote: (n: number, lote: string) => `Vas a aprobar ${n} propuestas del lote ${lote}. Ninguna de otro lote.`,
  confirmar: "Sí, aprobar el lote",
  loteAprobado: (n: number) => `Aprobadas ${n} propuestas del lote.`,
  datosPersonales: "Datos personales",
  navegar: "Navegar",
  pendientes: "Por revisar",
  anterior: "Propuesta anterior",
  siguiente: "Propuesta siguiente",
  revisar: "Revisar propuesta",
  posicion: (actual: number, total: number) => `${actual} de ${total}`,
  editando: "En edición",
  enRevision: "En revisión",
  editar: "Editar",
  contexto: "Contexto de la fuente",
};

const EN: typeof ES = {
  lista: "Items waiting for review",
  ayuda: "Shortcuts: A approve, E edit and approve, R reject, J next, K previous.",
  soloConsulta: "This memory cannot approve or reject from the app yet.",
  aprobar: "Approve",
  editarAprobar: "Edit and approve",
  rechazar: "Reject",
  papelera: "Rejected items stay 30 days in the inbox bin and are then deleted.",
  textoEditado: "Corrected text",
  guardarAprobar: "Approve with this text",
  cancelar: "Cancel",
  aprobado: "Approved.",
  rechazado: "Rejected. It stays 30 days in the inbox bin.",
  error: "Could not finish. The item is still in the inbox.",
  lote: (lote) => `Ingest batch ${lote}`,
  aprobarLote: (n) => `Approve the ${n} proposals of this batch`,
  confirmarLote: (n, lote) => `You will approve ${n} proposals of batch ${lote}. None from another batch.`,
  confirmar: "Yes, approve the batch",
  loteAprobado: (n) => `Approved ${n} proposals of the batch.`,
  datosPersonales: "Personal data",
  navegar: "Navigate",
  pendientes: "To review",
  anterior: "Previous proposal",
  siguiente: "Next proposal",
  revisar: "Review proposal",
  posicion: (actual, total) => `${actual} of ${total}`,
  editando: "Editing",
  enRevision: "In review",
  editar: "Edit",
  contexto: "Source context",
};

const TRAZOS_REVISION = {
  aprobar: "M5 12l4 4L19 6",
  editar: "m15 5 4 4 M4 20l5-1L20 8a2.8 2.8 0 0 0-4-4L5 15z",
  rechazar: "m6 6 12 12 M18 6 6 18",
  anterior: "m14 6-6 6 6 6",
  siguiente: "m10 6 6 6-6 6",
} as const;

function IconoRevision({ nombre }: { nombre: keyof typeof TRAZOS_REVISION }) {
  return (
    <svg className="icono" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={TRAZOS_REVISION[nombre]} />
    </svg>
  );
}

function esCampoDeTexto(objetivo: EventTarget | null): boolean {
  if (!(objetivo instanceof HTMLElement)) return false;
  return objetivo.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(objetivo.tagName);
}

function Extracto({ extracto, frase }: { extracto: string; frase?: string }) {
  const i = frase ? extracto.indexOf(frase) : -1;
  if (!frase || i < 0) return <blockquote>{extracto}</blockquote>;
  return (
    <blockquote>
      {extracto.slice(0, i)}
      <mark>{frase}</mark>
      {extracto.slice(i + frase.length)}
    </blockquote>
  );
}

export function Bandeja({ cliente: base, t, onPendientes }: Props) {
  const cliente = base as ClienteBandeja;
  const l = t === textos("en") ? EN : ES;

  const [elementos, setElementos] = useState<ElementoRevisable[] | null>(null);
  const [error, setError] = useState(false);
  const [metodos, setMetodos] = useState<string[] | null>(null);
  const [activo, setActivo] = useState(0);
  const [editando, setEditando] = useState<string | null>(null);
  const [loteAConfirmar, setLoteAConfirmar] = useState<string | null>(null);
  const [mensaje, setMensaje] = useState<string | null>(null);
  const ocupado = useRef(false);
  const tarjetas = useRef<(HTMLLIElement | null)[]>([]);

  useEffect(() => {
    if (elementos !== null) onPendientes?.(elementos.length);
  }, [elementos, onPendientes]);

  useEffect(() => {
    let vivo = true;
    cliente.bandeja
      .listar()
      .then((lista) => {
        if (vivo) setElementos(lista);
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
      })
      .catch(() => undefined);
    return () => {
      vivo = false;
    };
  }, [cliente]);

  const anunciado = (metodo: string) => metodos === null || metodos.includes(metodo);
  const aprobar = anunciado("bandeja.aprobar") ? cliente.bandeja.aprobar : undefined;
  const rechazar = anunciado("bandeja.rechazar") ? cliente.bandeja.rechazar : undefined;

  const quitar = useCallback((ids: string[]) => {
    setElementos((lista) => (lista ?? []).filter((e) => !ids.includes(e.id)));
  }, []);

  // Tras quitar elementos, la tarjeta activa no puede quedar fuera de la lista.
  useEffect(() => {
    if (elementos && activo > elementos.length - 1) setActivo(Math.max(0, elementos.length - 1));
  }, [elementos, activo]);

  const actuar = useCallback(
    async (accion: () => Promise<unknown>, ids: string[], exito: string) => {
      if (ocupado.current) return;
      ocupado.current = true;
      try {
        await accion();
        quitar(ids);
        setMensaje(exito);
      } catch {
        setMensaje(l.error);
      } finally {
        ocupado.current = false;
      }
    },
    [quitar, l],
  );

  const elementoActivo = elementos?.[activo];

  // Atajos de una tecla. No cuentan mientras se escribe en un campo ni con Ctrl, Alt o Cmd.
  useEffect(() => {
    function alPulsar(evento: KeyboardEvent) {
      if (evento.ctrlKey || evento.metaKey || evento.altKey || esCampoDeTexto(evento.target) ||
        document.querySelector('[aria-modal="true"]')) return;
      if (editando !== null || !elementos || elementos.length === 0) return;
      const tecla = evento.key.toLowerCase();
      if (tecla === "j") {
        evento.preventDefault();
        setActivo((i) => Math.min(i + 1, elementos.length - 1));
      } else if (tecla === "k") {
        evento.preventDefault();
        setActivo((i) => Math.max(i - 1, 0));
      } else if (!elementoActivo) {
        return;
      } else if (tecla === "a" && aprobar) {
        evento.preventDefault();
        void actuar(() => aprobar(elementoActivo.id), [elementoActivo.id], l.aprobado);
      } else if (tecla === "e" && aprobar) {
        evento.preventDefault();
        setEditando(elementoActivo.texto);
      } else if (tecla === "r" && rechazar) {
        evento.preventDefault();
        void actuar(() => rechazar(elementoActivo.id), [elementoActivo.id], l.rechazado);
      }
    }
    window.addEventListener("keydown", alPulsar);
    return () => window.removeEventListener("keydown", alPulsar);
  }, [elementos, elementoActivo, editando, aprobar, rechazar, actuar, l]);

  useEffect(() => {
    tarjetas.current[activo]?.scrollIntoView?.({ block: "nearest" });
  }, [activo]);

  if (error) return <p className="aviso">{t.errorCarga}</p>;
  if (elementos === null) return <p className="aviso">{t.cargando}</p>;
  if (elementos.length === 0) {
    return (
      <div className="bandeja">
        {mensaje && <p className="mensaje" role="status">{mensaje}</p>}
        <div className="bandeja-completa">
          <Icono nombre="bandeja" tamano={28} />
          <p className="vacio">{t.bandejaVacia}</p>
        </div>
      </div>
    );
  }

  // Aprobar en lote solo junta propuestas de un mismo lote de ingesta, nunca toda la bandeja.
  const delLote = (lote: string) => elementos.filter((e) => e.origen === "ingesta" && e.lote === lote);

  async function aprobarLote(lote: string) {
    if (!aprobar) return;
    const grupo = delLote(lote);
    setLoteAConfirmar(null);
    const hechos: string[] = [];
    for (const e of grupo) {
      try {
        await aprobar(e.id);
        hechos.push(e.id);
      } catch {
        quitar(hechos);
        setMensaje(l.error);
        return;
      }
    }
    quitar(hechos);
    setMensaje(l.loteAprobado(hechos.length));
  }

  return (
    <div className="bandeja">
      <div className="bandeja-cabecera">
        <p className="bandeja-total">{l.pendientes}<span className="bandeja-recuento">{elementos.length}</span></p>
        <div className="bandeja-navegacion" role="group" aria-label={l.navegar}>
          <span className="bandeja-posicion">{l.posicion(Math.min(activo + 1, elementos.length), elementos.length)}</span>
          <span className="bandeja-teclas" aria-hidden="true"><kbd>K</kbd><kbd>J</kbd></span>
          <button type="button" aria-label={l.anterior} aria-keyshortcuts="K" disabled={activo === 0 || editando !== null} onClick={() => setActivo((i) => Math.max(i - 1, 0))}>
            <IconoRevision nombre="anterior" />
          </button>
          <button type="button" aria-label={l.siguiente} aria-keyshortcuts="J" disabled={activo >= elementos.length - 1 || editando !== null} onClick={() => setActivo((i) => Math.min(i + 1, elementos.length - 1))}>
            <IconoRevision nombre="siguiente" />
          </button>
        </div>
      </div>
      {aprobar || rechazar ? <p className="oculto">{l.ayuda}</p> : <p className="bandeja-consulta">{l.soloConsulta}</p>}
      {mensaje && <p className="mensaje" role="status">{mensaje}</p>}
      <ul className="tarjetas" aria-label={l.lista}>
        {elementos.map((e, i) => {
          const esActiva = i === activo;
          const grupo = e.origen === "ingesta" && e.lote ? delLote(e.lote) : [];
          return (
            <li
              key={e.id}
              ref={(nodo) => {
                tarjetas.current[i] = nodo;
              }}
              className={esActiva ? "tarjeta tarjeta-revision activa" : "tarjeta tarjeta-revision"}
              aria-current={esActiva ? "true" : undefined}
              onClick={() => {
                if (editando === null) setActivo(i);
              }}
            >
              <div className="bandeja-origen">
                <button type="button" className="bandeja-indice" aria-label={`${l.revisar} ${i + 1}`} aria-pressed={esActiva} disabled={editando !== null && !esActiva} onClick={() => setActivo(i)}>
                  {String(i + 1).padStart(2, "0")}
                </button>
                <p className="meta">
                  {[t.origenes[e.origen], e.autor, e.modelo, e.fecha?.replace(/T(\d\d:\d\d):00Z$/, " · $1 UTC")].filter(Boolean).join(", ")}
                  {e.lote && ` · ${l.lote(e.lote)}`}
                </p>
                {esActiva && <span className="bandeja-estado">{editando !== null ? l.editando : l.enRevision}</span>}
              </div>
              <div className="bandeja-contenido">
                {esActiva && editando !== null ? (
                  <form
                    onSubmit={(ev) => {
                      ev.preventDefault();
                      if (!aprobar) return;
                      const texto = editando;
                      setEditando(null);
                      void actuar(() => aprobar(e.id, texto), [e.id], l.aprobado);
                    }}
                  >
                    <label>
                      {l.textoEditado}
                      <textarea autoFocus value={editando} onChange={(ev) => setEditando(ev.target.value)} rows={3} />
                    </label>
                    <div className="acciones">
                      <button type="submit" className="exito bandeja-aprobar"><IconoRevision nombre="aprobar" />{l.guardarAprobar}</button>
                      <button type="button" onClick={() => setEditando(null)}>
                        {l.cancelar}
                      </button>
                    </div>
                  </form>
                ) : (
                  <p className="texto-propuesta">{e.texto}</p>
                )}
                <p className="fuente">
                  <Icono nombre="documento" tamano={14} />
                  <span><span className="oculto">{t.fuente}: </span>{e.fuente}</span>
                </p>
                {e.extracto && (
                  <figure className="bandeja-contexto">
                    <figcaption>{l.contexto}</figcaption>
                    <Extracto extracto={e.extracto} frase={e.frase} />
                  </figure>
                )}
                {e.avisos.map((aviso, j) => (
                  <p key={j} className="alerta-datos">
                    <Icono nombre="aviso" tamano={14} />
                    {l.datosPersonales}: {aviso}
                  </p>
                ))}
                {(aprobar || rechazar) && editando === null && (
                  <div className="acciones barra-acciones">
                    {aprobar && (
                      <button type="button" className="exito bandeja-aprobar" aria-keyshortcuts="A" onClick={() => void actuar(() => aprobar(e.id), [e.id], l.aprobado)}>
                        <IconoRevision nombre="aprobar" />
                        {l.aprobar}
                        <kbd aria-hidden="true">A</kbd>
                      </button>
                    )}
                    {aprobar && (
                      <button
                        type="button"
                        aria-label={l.editarAprobar}
                        aria-keyshortcuts="E"
                        onClick={() => {
                          setActivo(i);
                          setEditando(e.texto);
                        }}
                      >
                        <IconoRevision nombre="editar" />
                        {l.editar}
                        <kbd aria-hidden="true">E</kbd>
                      </button>
                    )}
                    {rechazar && (
                      <button
                        type="button"
                        className="peligro"
                        aria-keyshortcuts="R"
                        title={l.papelera}
                        onClick={() => void actuar(() => rechazar(e.id), [e.id], l.rechazado)}
                      >
                        <IconoRevision nombre="rechazar" />
                        {l.rechazar}
                        <kbd aria-hidden="true">R</kbd>
                      </button>
                    )}
                    {aprobar && e.lote && grupo.length > 1 && loteAConfirmar !== e.lote && (
                      <button type="button" className="fantasma bandeja-lote" onClick={() => setLoteAConfirmar(e.lote ?? null)}>
                        {l.aprobarLote(grupo.length)}
                      </button>
                    )}
                  </div>
                )}
                {rechazar && esActiva && <p className="bandeja-papelera"><Icono nombre="reloj" tamano={12} />{l.papelera}</p>}
                {e.lote && loteAConfirmar === e.lote && esActiva && (
                  <div role="alert" className="confirmar-lote">
                    <p>{l.confirmarLote(grupo.length, e.lote)}</p>
                    <div className="acciones">
                      <button type="button" className="exito bandeja-aprobar" onClick={() => void aprobarLote(e.lote ?? "")}>
                        {l.confirmar}
                      </button>
                      <button type="button" onClick={() => setLoteAConfirmar(null)}>
                        {l.cancelar}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
