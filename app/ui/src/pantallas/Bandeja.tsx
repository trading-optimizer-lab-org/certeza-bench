import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import type { Cliente } from "../api/cliente";
import type { ElementoBandeja } from "../api/tipos";
import { textos, type Textos } from "../i18n";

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
};

const ACTIVA: CSSProperties = { outline: "3px solid #2563eb", outlineOffset: "2px" };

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

export function Bandeja({ cliente: base, t }: Props) {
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
      if (evento.ctrlKey || evento.metaKey || evento.altKey || esCampoDeTexto(evento.target)) return;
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
      <>
        {mensaje && <p role="status">{mensaje}</p>}
        <p className="vacio">{t.bandejaVacia}</p>
      </>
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
    <>
      <p className="meta">{aprobar || rechazar ? l.ayuda : l.soloConsulta}</p>
      {mensaje && <p role="status">{mensaje}</p>}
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
              className="tarjeta"
              aria-current={esActiva ? "true" : undefined}
              style={esActiva ? ACTIVA : undefined}
              onClick={() => setActivo(i)}
            >
              <p className="meta">
                {[t.origenes[e.origen], e.autor, e.modelo, e.fecha].filter(Boolean).join(", ")}
                {e.lote && ` · ${l.lote(e.lote)}`}
              </p>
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
                  <button type="submit">{l.guardarAprobar}</button>
                  <button type="button" onClick={() => setEditando(null)}>
                    {l.cancelar}
                  </button>
                </form>
              ) : (
                <p>{e.texto}</p>
              )}
              <p className="fuente">
                {t.fuente}: {e.fuente}
              </p>
              {e.extracto && <Extracto extracto={e.extracto} frase={e.frase} />}
              {e.avisos.map((aviso, j) => (
                <p key={j} className="alerta-datos">
                  {l.datosPersonales}: {aviso}
                </p>
              ))}
              {(aprobar || rechazar) && editando === null && (
                <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                  {aprobar && (
                    <button type="button" aria-keyshortcuts="A" onClick={() => void actuar(() => aprobar(e.id), [e.id], l.aprobado)}>
                      {l.aprobar}
                    </button>
                  )}
                  {aprobar && (
                    <button
                      type="button"
                      aria-keyshortcuts="E"
                      onClick={() => {
                        setActivo(i);
                        setEditando(e.texto);
                      }}
                    >
                      {l.editarAprobar}
                    </button>
                  )}
                  {rechazar && (
                    <button
                      type="button"
                      aria-keyshortcuts="R"
                      title={l.papelera}
                      onClick={() => void actuar(() => rechazar(e.id), [e.id], l.rechazado)}
                    >
                      {l.rechazar}
                    </button>
                  )}
                  {aprobar && e.lote && grupo.length > 1 && loteAConfirmar !== e.lote && (
                    <button type="button" onClick={() => setLoteAConfirmar(e.lote ?? null)}>
                      {l.aprobarLote(grupo.length)}
                    </button>
                  )}
                </div>
              )}
              {rechazar && esActiva && <p className="meta">{l.papelera}</p>}
              {e.lote && loteAConfirmar === e.lote && esActiva && (
                <div role="alert">
                  <p>{l.confirmarLote(grupo.length, e.lote)}</p>
                  <button type="button" onClick={() => void aprobarLote(e.lote ?? "")}>
                    {l.confirmar}
                  </button>
                  <button type="button" onClick={() => setLoteAConfirmar(null)}>
                    {l.cancelar}
                  </button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </>
  );
}
