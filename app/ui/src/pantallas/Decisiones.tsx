import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Cliente } from "../api/cliente";
import {
  campoTexto, type Capacidades, type Decision, type ExamenEjecutarResult,
  type Metrica, type ModoPrivacidad, type SaludResumenResult,
} from "../api/tipos";
import type { Textos } from "../i18n";
import { Icono } from "../iconos";
import "./Decisiones.css";

interface Props {
  cliente: Cliente;
  t: Textos;
  modo: ModoPrivacidad | null;
  metodos: Capacidades;
}

const COLOR_ESTADO: Record<string, string> = { vigente: "verde", anulada: "roja", cuarentena: "ambar" };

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

  const recuento = (id: string) => (lista ?? []).filter((d) => id === "todos" || estadoDe(d) === id).length;
  const pildoras = [["todos", "Todas"], ["vigente", "Vigentes"], ["sustituida", "Sustituidas"], ["anulada", "Anuladas"], ["cuarentena", "En cuarentena"]] as const;
  const hayFiltros = estado !== "todos" || !!autor || !!desde || !!hasta;

  return (
    <section className="libro-acuerdos">
      <div className="libro-cabecera">
        <div className="libro-rotulo">
          <Icono nombre="decisiones" tamano={18} />
          <span>Libro de acuerdos</span>
          {lista && <span className="libro-total">{lista.length} {lista.length === 1 ? "decisión" : "decisiones"}</span>}
        </div>
        {puedeDecidir && <button type="button" className="primario" disabled={guardando} onClick={() => abrirFormulario()}>
          <Icono nombre="mas" />Nueva decisión
        </button>}
      </div>
      {mensaje && <p role="status" className="mensaje">{mensaje}</p>}
      {formulario && <form key={formulario.sustituye?.id ?? "nueva"} onSubmit={guardar} className="tarjeta formulario-decision" aria-labelledby="titulo-formulario-decision">
        <div className="libro-titulo-panel">
          <h2 id="titulo-formulario-decision">{formulario.sustituye ? `Sustituir ${formulario.sustituye.titulo}` : "Nueva decisión"}</h2>
          {formulario.sustituye && <code>{formulario.sustituye.id}</code>}
        </div>
        <fieldset disabled={guardando}>
          <div className="rejilla-campos">
            <label className="campo">Título <input name="titulo" defaultValue={formulario.sustituye?.titulo} maxLength={120} required /></label>
            <label className="campo">Responde a <input name="responde_a" maxLength={400} /></label>
            <label className="campo campo-ancho">Decisión <textarea name="decision" maxLength={800} required rows={3} /></label>
            <label className="campo">Motivo <textarea name="motivo" maxLength={400} rows={2} /></label>
            <label className="campo">Alternativa descartada <textarea name="descartado" maxLength={400} rows={2} /></label>
          </div>
          <div className="acciones">
            <button type="submit" className="primario"><Icono nombre="decisiones" />{formulario.sustituye ? "Guardar sustitución" : "Guardar decisión"}</button>
            <button type="button" onClick={() => setFormulario(null)}>Cancelar</button>
          </div>
        </fieldset>
        {errorGuardado && <p role="alert">{errorGuardado}</p>}
      </form>}

      <div className="segmentado libro-estados" role="group" aria-label="Filtro rápido por estado">
        {pildoras.map(([id, nombre]) => (
          <button key={id} type="button" aria-pressed={estado === id} onClick={() => setEstado(id)}>
            {nombre} <span className="libro-cantidad">{lista ? recuento(id) : "—"}</span>
          </button>
        ))}
      </div>
      <fieldset className="barra-filtros libro-filtros">
        <legend className="oculto">Filtrar decisiones</legend>
        <label className="filtro">Estado{" "}
          <select value={estado} onChange={(e) => setEstado(e.target.value)}>
            <option value="todos">Todos</option>
            {Object.entries(etiquetas).map(([id, etiqueta]) => <option key={id} value={id}>{etiqueta}</option>)}
          </select>
        </label>
        <label className="filtro">Autor o agente <span className="libro-autor"><Icono nombre="buscar" /><input value={autor} placeholder="Buscar procedencia" onChange={(e) => setAutor(e.target.value)} /></span></label>
        <label className="filtro">Desde <input type="date" value={desde} max={hasta || undefined} onChange={(e) => setDesde(e.target.value)} /></label>
        <label className="filtro">Hasta <input type="date" value={hasta} min={desde || undefined} onChange={(e) => setHasta(e.target.value)} /></label>
      </fieldset>
      {hayFiltros && <div className="libro-filtros-activos">
        <span>{filtradas.length} {filtradas.length === 1 ? "decisión encontrada" : "decisiones encontradas"}</span>
        <button type="button" className="fantasma pequeno" onClick={() => { setEstado("todos"); setAutor(""); setDesde(""); setHasta(""); }}>Limpiar filtros</button>
      </div>}
      {errorLista && <p role="alert" className="mensaje error">{t.errorCarga}</p>}
      {!lista && !errorLista && <p role="status" className="meta">{t.cargando}</p>}
      {lista && (filtradas.length ? <>
        <LineaTemporal decisiones={filtradas} />
        {cadena.length > 0 && <CadenaSustituciones decisiones={cadena} elegida={historia} etiquetas={etiquetas} cerrar={() => setHistoria(undefined)} />}
        <div className="libro-registro-cabecera">
          <h2>Acuerdos registrados</h2>
          <span>Más recientes primero</span>
        </div>
        <ul className="acuerdos-lista">
          {[...filtradas].reverse().map((d) => {
            const estadoDecision = estadoDe(d);
            return (
              <li key={d.id} className={`acuerdo acuerdo-${estadoDecision}${historia === d.id ? " acuerdo-elegido" : ""}`}>
                <div className="acuerdo-margen">
                  <time dateTime={d.fecha}>{d.fecha.slice(0, 10)}</time>
                  <span className="acuerdo-id">{d.id}</span>
                </div>
                <div className="acuerdo-contenido">
                  <div className="acuerdo-procedencia">
                    <span className={`insignia punto ${COLOR_ESTADO[estadoDecision] ?? ""}`}>{etiquetas[estadoDecision]}</span>
                    {identidades(d) && <span className="acuerdo-autor">{identidades(d)}</span>}
                  </div>
                  <h2>{d.titulo}</h2>
                  <p className="cuerpo-decision">{d.decision}</p>
                  {(d.motivo || d.descartado) && <dl className="acuerdo-detalles">
                    {d.motivo && <div><dt>Motivo</dt><dd>{d.motivo}</dd></div>}
                    {d.descartado && <div><dt>Alternativa descartada</dt><dd>{d.descartado}</dd></div>}
                  </dl>}
                  <div className="acciones acuerdo-acciones">
                    <button type="button" className="pequeno fantasma" aria-expanded={historia === d.id}
                      onClick={() => setHistoria(historia === d.id ? undefined : d.id)}><Icono nombre="enlace" />Ver cadena</button>
                    {puedeSustituir && estadoDecision === "vigente" && (
                      <button type="button" className="pequeno fantasma" disabled={guardando} onClick={() => abrirFormulario(d)}><Icono nombre="reloj" />Sustituir</button>
                    )}
                    {d.sustituida_por && <span className="acuerdo-referencia">Sustituida por <code>{d.sustituida_por}</code></span>}
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      </> : <p className="vacio">{lista.length ? "No hay decisiones para estos filtros." : t.decisionesVacias}</p>)}
      {cadena.length > 0 && !filtradas.length && <CadenaSustituciones decisiones={cadena} elegida={historia} etiquetas={etiquetas} cerrar={() => setHistoria(undefined)} />}

      {(puedeSalud || puedeExamen) && <SaludYExamen cliente={cliente} t={t} modo={modo}
        puedeSalud={!!puedeSalud} puedeExamen={!!puedeExamen}
        revision={revisionSalud} />}
    </section>
  );
}

function LineaTemporal({ decisiones }: { decisiones: Decision[] }) {
  const contenedor = useRef<HTMLDivElement>(null);
  const [espacio, setEspacio] = useState(0);
  useEffect(() => {
    if (!contenedor.current || typeof ResizeObserver === "undefined") return;
    const observador = new ResizeObserver(([entrada]) => {
      if (entrada) setEspacio(Math.floor(entrada.contentRect.width));
    });
    observador.observe(contenedor.current);
    return () => observador.disconnect();
  }, []);
  const vertical = espacio > 0 && espacio < Math.min(780, decisiones.length * 195);
  const ancho = vertical ? espacio : Math.max(espacio, decisiones.length * 194);
  const alto = vertical ? decisiones.length * 60 : 112;
  return (
    <section className="linea-temporal">
      <div className="libro-titulo-panel">
        <h3><Icono nombre="reloj" />Línea temporal</h3>
        <span className="libro-cronologia">Orden cronológico</span>
      </div>
      <div ref={contenedor} className="libro-cronologia-desplazable" tabIndex={0} role="region" aria-label="Línea temporal desplazable">
        <svg role="img" aria-label="Decisiones en orden cronológico" width={ancho} height={alto}>
          <line x1={vertical ? 12 : 28} y1={vertical ? 28 : 45} x2={vertical ? 12 : ancho - 28}
            y2={vertical ? alto - 32 : 45} stroke="var(--linea)" />
          {decisiones.map((d, i) => {
            const x = vertical ? 12 : (i + .5) * ancho / decisiones.length;
            const y = vertical ? 28 + i * 60 : 45;
            const estado = estadoDe(d);
            const vigente = estado === "vigente";
            const color = vigente ? "var(--firme)" : estado === "cuarentena" ? "var(--verifica)" : estado === "anulada" ? "var(--peligro)" : "var(--texto-3)";
            return <g key={d.id} transform={`translate(${x} ${y})`} textAnchor={vertical ? "start" : "middle"} className={`cronologia-${estado}`}>
              <title>{d.titulo}</title>
              <circle r={10} fill="var(--panel)" />
              <circle r={vigente ? 6 : 4} fill={vigente ? color : "var(--panel)"} stroke={color} strokeWidth={1.5} />
              {vigente && <circle r={10} fill="none" stroke="var(--firme-borde)" />}
              <text x={vertical ? 22 : 0} y={vertical ? -3 : -24} fontSize={12} fill="var(--texto-3)">{d.fecha.slice(0, 10)}</text>
              <text x={vertical ? 22 : 0} y={vertical ? 16 : 29} fontSize={12} fill="var(--texto-2)">{d.titulo.length > 24 ? d.titulo.slice(0, 23) + "…" : d.titulo}</text>
              <text x={vertical ? 106 : 0} y={vertical ? -3 : 49} fontSize={11} fontFamily="var(--fuente-mono)" fill="var(--texto-3)">{d.id}</text>
            </g>;
          })}
        </svg>
      </div>
    </section>
  );
}

function CadenaSustituciones({ decisiones, elegida, etiquetas, cerrar }: {
  decisiones: Decision[];
  elegida?: string;
  etiquetas: Record<string, string>;
  cerrar: () => void;
}) {
  return <section className="cadena-acuerdos" aria-label="Historial de sustituciones">
    <div className="libro-titulo-panel">
      <h2><Icono nombre="enlace" />Cadena de sustituciones</h2>
      <button type="button" className="fantasma icono-boton libro-cerrar" aria-label="Cerrar cadena" onClick={cerrar}><Icono nombre="mas" /></button>
    </div>
    <ol>{decisiones.map((d) => <li key={d.id} className={d.id === elegida ? "cadena-elegida" : undefined}>
      <span className={`cadena-nodo ${estadoDe(d) === "vigente" ? "cadena-vigente" : ""}`} aria-hidden="true" />
      <div className="cadena-entrada">
        <div className="cadena-metadatos"><code>{d.id}</code><time dateTime={d.fecha}>{d.fecha.slice(0, 10)}</time><span>{etiquetas[estadoDe(d)]}</span></div>
        <strong>{d.titulo}</strong>
        {d.sustituye && <span className="cadena-enlace">Sustituye a {d.sustituye}</span>}
      </div>
    </li>)}</ol>
  </section>;
}

function DatosMetrica({ metrica, destacada = false }: { metrica: Pick<Metrica, "titulo" | "valor" | "unidad" | "formula">; destacada?: boolean }) {
  const porcentaje = metrica.unidad.trim() === "%" && metrica.valor !== null ? Math.min(100, Math.max(0, metrica.valor)) : null;
  const unidad = metrica.valor === 1 && metrica.unidad === "decisiones" ? "decisión" : metrica.unidad;
  return <div className={`metrica-acuerdo${destacada ? " metrica-destacada" : ""}`}>
    <dt>{metrica.titulo}</dt>
    <dd><span className="kpi-valor">{metrica.valor === null ? "Sin datos" : `${metrica.valor} ${unidad}`}</span>
      {porcentaje !== null && <span className="metrica-regla" aria-hidden="true"><span style={{ width: `${porcentaje}%` }} /></span>}
      <small>Fórmula · {metrica.formula}</small>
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

  return <section className="salud-acuerdos">
    <div className="libro-registro-cabecera"><h2>Salud y examen</h2><Icono nombre="decisiones" tamano={18} /></div>
    {puedeSalud && !salud && !errorSalud && <p role="status" className="meta">{t.cargando}</p>}
    {errorSalud && <p role="alert" className="mensaje error">{t.errorCarga}</p>}
    {salud && <dl className="kpis">
      <DatosMetrica metrica={salud.salud} destacada />
      {Object.entries(salud.metricas).map(([id, metrica]) => <DatosMetrica key={id} metrica={metrica} />)}
    </dl>}
    {puedeExamen && <section className="examen-acuerdos" aria-label="Examen de la memoria">
      <div className="examen-cabecera">
        <div><h3>Examen de la memoria</h3><p className="meta">Examen léxico sobre una copia temporal.{modo === "air-gapped" && " Se ejecuta localmente."}</p></div>
        <button type="button" disabled={examinando} onClick={() => void examinar()}><Icono nombre="decisiones" />Ejecutar examen</button>
      </div>
      {examinando && <p role="status">{t.cargando}</p>}
      {errorExamen && <p role="alert" className="mensaje error">{t.errorCarga}</p>}
      {examen && <section className={`examen-resultados ${examen.ok ? "examen-correcto" : "examen-incidencias"}`} aria-label="Resultados del examen">
        <p role="status" className="examen-resumen"><Icono nombre={examen.ok ? "decisiones" : "aviso"} />{examen.aciertos} de {examen.preguntas} aciertos · {examen.ok ? "Completado" : "Con incidencias"}</p>
        <dl className="kpis"><DatosMetrica metrica={examen.tasa} /></dl>
        <ul className="examen-detalle">{examen.detalle.map((d, i) => <li key={i}>
          <Icono nombre={d.ok ? "decisiones" : "aviso"} />
          <span className="examen-pregunta">{d.pregunta}</span><span className="examen-veredicto">{d.estado.replaceAll("_", " ")} · {d.ok ? "Correcta" : "Fallo"}</span>
        </li>)}</ul>
      </section>}
    </section>}
  </section>;
}
