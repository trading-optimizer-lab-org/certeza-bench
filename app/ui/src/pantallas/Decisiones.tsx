import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Cliente } from "../api/cliente";
import {
  campoTexto, type Capacidades, type Decision, type ExamenEjecutarResult,
  type Metrica, type ModoPrivacidad, type SaludResumenResult,
} from "../api/tipos";
import type { Textos } from "../i18n";

interface Props {
  cliente: Cliente;
  t: Textos;
  modo: ModoPrivacidad | null;
  metodos: Capacidades;
}

function estadoDe(d: Decision) {
  if (d.anulada || d.status === "anulada" || (d.estado === "sustituida" && !d.sustituida_por)) return "anulada";
  return d.estado;
}

function identidades(d: Decision) {
  return [campoTexto(d.procedencia, "autor"), campoTexto(d.procedencia, "agente")].filter(Boolean).join(" · ");
}

function ordenar(a: Decision, b: Decision) {
  return a.fecha.localeCompare(b.fecha) || a.id.localeCompare(b.id);
}

function historial(origen: Decision, lista: Decision[]) {
  const porId = new Map(lista.map((d) => [d.id, d]));
  const sucesoras = new Map<string, string[]>();
  for (const { id, sustituye } of lista) {
    if (sustituye) sucesoras.set(sustituye, [...sucesoras.get(sustituye) ?? [], id]);
  }
  const visitadas = new Set([origen.id]);
  const cadena = [origen];
  for (const d of cadena) {
    for (const id of [d.sustituye, d.sustituida_por, ...sucesoras.get(d.id) ?? []]) {
      const entrada = porId.get(id);
      if (!entrada || visitadas.has(id)) continue;
      visitadas.add(id);
      cadena.push(entrada);
    }
  }
  return cadena.sort(ordenar);
}

export function Decisiones({ cliente, t, modo, metodos }: Props) {
  const [lista, setLista] = useState<Decision[] | null>(null);
  const [estado, setEstado] = useState("todos");
  const [autor, setAutor] = useState("");
  const [desde, setDesde] = useState("");
  const [hasta, setHasta] = useState("");
  const [historia, setHistoria] = useState<string>();
  const [formulario, setFormulario] = useState<{ sustituye?: Decision } | null>(null);
  const [guardando, setGuardando] = useState(false);
  const [errorLista, setErrorLista] = useState(false);
  const [errorGuardado, setErrorGuardado] = useState("");
  const [mensaje, setMensaje] = useState("");
  const [revisionSalud, setRevisionSalud] = useState(0);
  const operacion = useRef<{ datos: string; clave: string } | undefined>(undefined);
  const puedeDecidir = metodos?.includes("decisiones.decidir");
  const puedeSustituir = metodos?.includes("decisiones.sustituir");
  const puedeSalud = metodos?.includes("salud.resumen");
  const puedeExamen = metodos?.includes("examen.ejecutar");
  const etiquetas = { vigente: t.vigente, sustituida: t.sustituida, anulada: "Anulada", cuarentena: "En cuarentena" };

  useEffect(() => {
    let vivo = true;
    cliente.decisiones.listar()
      .then((decisiones) => { if (vivo) setLista(decisiones); })
      .catch(() => { if (vivo) setErrorLista(true); });
    return () => { vivo = false; };
  }, [cliente]);

  function abrirFormulario(sustituye?: Decision) {
    setMensaje("");
    setErrorGuardado("");
    operacion.current = undefined;
    setFormulario({ sustituye });
  }

  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (guardando || !formulario) return;
    const campos = new FormData(e.currentTarget);
    const texto = (nombre: string) => String(campos.get(nombre) ?? "").trim();
    const titulo = texto("titulo");
    const decision = texto("decision");
    if (!titulo || !decision) {
      setErrorGuardado("Escribe un título y una decisión.");
      return;
    }
    const datos = {
      titulo, decision,
      ...(texto("motivo") && { motivo: texto("motivo") }),
      ...(texto("descartado") && { descartado: texto("descartado") }),
      ...(texto("responde_a") && { responde_a: texto("responde_a") }),
    };
    setGuardando(true);
    setErrorGuardado("");
    setMensaje("");
    try {
      const datosActuales = JSON.stringify(datos);
      if (!formulario.sustituye && operacion.current?.datos !== datosActuales) {
        operacion.current = { datos: datosActuales, clave: crypto.randomUUID() };
      }
      const resultado = formulario.sustituye
        ? await cliente.decisiones.sustituir({ ...datos, sustituye: formulario.sustituye.id })
        : await cliente.decisiones.decidir({ ...datos, clave: operacion.current?.clave });
      setFormulario(null);
      setRevisionSalud((r) => r + 1);
      setMensaje(resultado.confianza === "cuarentena"
        ? `La decisión ${resultado.id} queda pendiente de revisión en la bandeja.`
        : `Decisión ${resultado.id} guardada.`);
      setHistoria(resultado.id);
      try {
        setLista(await cliente.decisiones.listar());
        setErrorLista(false);
      } catch {
        setErrorLista(true);
      }
    } catch {
      setErrorGuardado(t.errorCarga);
    } finally {
      setGuardando(false);
    }
  }

  const filtradas = (lista ?? []).filter((d) =>
    (estado === "todos" || estadoDe(d) === estado)
    && identidades(d).toLocaleLowerCase().includes(autor.trim().toLocaleLowerCase())
    && (!desde || d.fecha.slice(0, 10) >= desde)
    && (!hasta || d.fecha.slice(0, 10) <= hasta)
  ).sort(ordenar);
  const elegida = lista?.find((d) => d.id === historia);
  const cadena = elegida && lista ? historial(elegida, lista) : [];

  return (
    <section>
      {puedeDecidir && <button type="button" disabled={guardando} onClick={() => abrirFormulario()}>Nueva decisión</button>}
      {mensaje && <p role="status">{mensaje}</p>}
      {formulario && <form key={formulario.sustituye?.id ?? "nueva"} onSubmit={guardar} className="tarjeta">
        <h2>{formulario.sustituye ? `Sustituir ${formulario.sustituye.titulo}` : "Nueva decisión"}</h2>
        <fieldset disabled={guardando}>
          <p><label>Título <input name="titulo" defaultValue={formulario.sustituye?.titulo} maxLength={120} required /></label></p>
          <p><label>Decisión <textarea name="decision" maxLength={800} required /></label></p>
          <p><label>Motivo <textarea name="motivo" maxLength={400} /></label></p>
          <p><label>Alternativa descartada <textarea name="descartado" maxLength={400} /></label></p>
          <p><label>Responde a <input name="responde_a" maxLength={400} /></label></p>
          <button type="submit">{formulario.sustituye ? "Guardar sustitución" : "Guardar decisión"}</button>{" "}
          <button type="button" onClick={() => setFormulario(null)}>Cancelar</button>
        </fieldset>
        {errorGuardado && <p role="alert">{errorGuardado}</p>}
      </form>}

      <fieldset>
        <legend>Filtrar decisiones</legend>
        <label>Estado{" "}
          <select value={estado} onChange={(e) => setEstado(e.target.value)}>
            <option value="todos">Todos</option>
            {Object.entries(etiquetas).map(([id, etiqueta]) => <option key={id} value={id}>{etiqueta}</option>)}
          </select>
        </label>{" "}
        <label>Autor o agente <input value={autor} onChange={(e) => setAutor(e.target.value)} /></label>{" "}
        <label>Desde <input type="date" value={desde} max={hasta || undefined} onChange={(e) => setDesde(e.target.value)} /></label>{" "}
        <label>Hasta <input type="date" value={hasta} min={desde || undefined} onChange={(e) => setHasta(e.target.value)} /></label>
      </fieldset>
      {errorLista && <p role="alert" className="aviso">{t.errorCarga}</p>}
      {!lista && !errorLista && <p role="status">{t.cargando}</p>}
      {lista && (filtradas.length ? <>
        <LineaTemporal decisiones={filtradas} />
        <ul className="tarjetas">
          {[...filtradas].reverse().map((d) => (
            <li key={d.id} className={estadoDe(d) === "vigente" ? "tarjeta" : "tarjeta sustituida"}>
              <p className="meta">{etiquetas[estadoDe(d)]} · <time>{d.fecha}</time>{identidades(d) && ` · ${identidades(d)}`}</p>
              <h2>{d.titulo}</h2>
              <p>{d.decision}</p>
              {d.motivo && <p>Motivo · {d.motivo}</p>}
              {d.descartado && <p>Alternativa descartada · {d.descartado}</p>}
              <button type="button" aria-expanded={historia === d.id}
                onClick={() => setHistoria(historia === d.id ? undefined : d.id)}>Ver cadena</button>{" "}
              {puedeSustituir && estadoDe(d) === "vigente" && (
                <button type="button" disabled={guardando} onClick={() => abrirFormulario(d)}>Sustituir</button>
              )}
            </li>
          ))}
        </ul>
      </> : <p className="vacio">{lista.length ? "No hay decisiones para estos filtros." : t.decisionesVacias}</p>)}
      {cadena.length > 0 && <section className="tarjeta" aria-label="Historial de sustituciones">
        <h2>Cadena de sustituciones</h2>
        <ol>{cadena.map((d) => <li key={d.id}>
          <strong>{d.titulo}</strong> · {d.id} · <time>{d.fecha}</time> · {etiquetas[estadoDe(d)]}
          {d.sustituye && <> · Sustituye a {d.sustituye}</>}
        </li>)}</ol>
      </section>}

      {(puedeSalud || puedeExamen) && <SaludYExamen cliente={cliente} t={t} modo={modo}
        puedeSalud={!!puedeSalud} puedeExamen={!!puedeExamen}
        revision={revisionSalud} />}
    </section>
  );
}

function LineaTemporal({ decisiones }: { decisiones: Decision[] }) {
  const ancho = Math.max(220, decisiones.length * 164);
  return (
    <section>
      <h2>Línea temporal</h2>
      <div style={{ overflowX: "auto", maxWidth: "100%" }} tabIndex={0} role="region" aria-label="Línea temporal desplazable">
        <svg role="img" aria-label="Decisiones en orden cronológico" viewBox={`0 0 ${ancho} 90`}
          width={ancho} height={90} style={{ display: "block" }}>
          <line x1={18} y1={41} x2={ancho - 18} y2={41} stroke="var(--linea)" strokeWidth={2} />
          {decisiones.map((d, i) => {
            const x = 82 + i * 164;
            return <g key={d.id} textAnchor="middle" fill="currentColor">
              <title>{d.titulo}</title>
              <circle cx={x} cy={41} r={5} fill={estadoDe(d) === "vigente" ? "var(--firme)" : "var(--no-consta)"} />
              <text x={x} y={24} fontSize={13}>{d.fecha.slice(0, 10)}</text>
              <text x={x} y={66} fontSize={12}>{d.titulo.length > 22 ? d.titulo.slice(0, 21) + "…" : d.titulo}</text>
            </g>;
          })}
        </svg>
      </div>
    </section>
  );
}

function DatosMetrica({ metrica }: { metrica: Pick<Metrica, "titulo" | "valor" | "unidad" | "formula"> }) {
  return <div>
    <dt>{metrica.titulo}</dt>
    <dd>{metrica.valor === null ? "Sin datos" : `${metrica.valor} ${metrica.unidad}`}
      <br /><small>Fórmula · {metrica.formula}</small>
    </dd>
  </div>;
}

function SaludYExamen({ cliente, t, modo, puedeSalud, puedeExamen, revision }: Omit<Props, "metodos"> & {
  puedeSalud: boolean;
  puedeExamen: boolean;
  revision: number;
}) {
  const [salud, setSalud] = useState<SaludResumenResult>();
  const [examen, setExamen] = useState<ExamenEjecutarResult>();
  const [errorSalud, setErrorSalud] = useState(false);
  const [errorExamen, setErrorExamen] = useState(false);
  const [examinando, setExaminando] = useState(false);

  useEffect(() => {
    if (!puedeSalud) return;
    let vivo = true;
    cliente.salud.resumen()
      .then((r) => { if (vivo) { setSalud(r); setErrorSalud(false); } })
      .catch(() => { if (vivo) setErrorSalud(true); });
    return () => { vivo = false; };
  }, [cliente, puedeSalud, revision]);

  async function examinar() {
    if (examinando) return;
    setExaminando(true);
    setErrorExamen(false);
    setExamen(undefined);
    try {
      setExamen(await cliente.examen.ejecutar());
    } catch {
      setErrorExamen(true);
    } finally {
      setExaminando(false);
    }
  }

  return <section className="tarjeta">
    <h2>Salud y examen</h2>
    {puedeSalud && !salud && !errorSalud && <p role="status">{t.cargando}</p>}
    {errorSalud && <p role="alert">{t.errorCarga}</p>}
    {salud && <dl>
      <DatosMetrica metrica={salud.salud} />
      {Object.entries(salud.metricas).map(([id, metrica]) => <DatosMetrica key={id} metrica={metrica} />)}
    </dl>}
    {puedeExamen && <>
      <p className="meta">Examen léxico sobre una copia temporal.{modo === "air-gapped" && " Se ejecuta localmente."}</p>
      <button type="button" disabled={examinando} onClick={() => void examinar()}>Ejecutar examen</button>
      {examinando && <p role="status">{t.cargando}</p>}
      {errorExamen && <p role="alert">{t.errorCarga}</p>}
      {examen && <section aria-label="Resultados del examen">
        <p role="status">{examen.aciertos} de {examen.preguntas} aciertos · {examen.ok ? "Completado" : "Con incidencias"}</p>
        <dl><DatosMetrica metrica={examen.tasa} /></dl>
        <ul>{examen.detalle.map((d, i) => <li key={i}>
          {d.pregunta} · {d.estado} · {d.ok ? "Correcta" : "Fallo"}
        </li>)}</ul>
      </section>}
    </>}
  </section>;
}
