import { useCallback, useEffect, useState, type FormEvent, type KeyboardEvent } from "react";
import type { Cliente } from "../api/cliente";
import { campoTexto, type BuscarAskResult, type Capacidades, type ModoPrivacidad, type ResultadoBusqueda } from "../api/tipos";
import type { Textos } from "../i18n";
import { Icono } from "../iconos";
import "./Preguntas.css";

interface Props {
  cliente: Cliente;
  t: Textos;
  modo: ModoPrivacidad | null;
  metodos: Capacidades;
}

type Capa = "todas" | "proyecto" | "privada" | "equipo";
type Resultado =
  | { tipo: "pregunta"; respuesta: BuscarAskResult | null; q: string; capa: Capa; aFecha: string }
  | { tipo: "busqueda"; filas: ResultadoBusqueda[]; q: string; capa: Capa };

const BANDAS = { FIRME: "firme", VERIFICA: "verifica", "NO CONSTA": "no-consta", "": "no-consta" };

function capaDe(fila: Record<string, unknown> | null | undefined, porDefecto: Capa) {
  return campoTexto(fila, "capa") || porDefecto;
}

function capaRespuesta(respuesta: BuscarAskResult, porDefecto: Capa) {
  return campoTexto(respuesta, "capa") || capaDe(respuesta.top, porDefecto);
}

function preguntaDeCapa(respuesta: BuscarAskResult, capa: Capa, porDefecto: Capa) {
  if (capa === "todas" || capaRespuesta(respuesta, porDefecto) === capa) return respuesta;
  const capas: unknown = respuesta.capas;
  if (!Array.isArray(capas)) return null;
  for (const fila of capas) {
    if (fila?.capa !== capa || !Array.isArray(fila.ids) || typeof fila.texto !== "string") continue;
    if (!Object.hasOwn(BANDAS, fila.banda) || !["respuesta", "zona_gris", "sin_resultados",
      "premisa_desmentida", "no_consta"].includes(fila.estado)) continue;
    return fila as BuscarAskResult;
  }
  return null;
}

export function Preguntas({ cliente, t, modo, metodos }: Props) {
  const [pregunta, setPregunta] = useState("");
  const [aFecha, setAFecha] = useState("");
  const [capa, setCapa] = useState<Capa>("todas");
  const [resultado, setResultado] = useState<Resultado | null>(null);
  const [ampliado, setAmpliado] = useState<{ id: string; texto: string } | null>(null);
  const [elegido, setElegido] = useState<string>();
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");
  const [ocupado, setOcupado] = useState(false);
  const escritorio = cliente.transporte !== "http";
  const capaLocal = escritorio ? "proyecto" : "equipo";
  const puedeBuscar = metodos?.includes("buscar.search") ?? false;
  const puedeExpandir = metodos?.includes("buscar.expand") ?? false;
  const respuesta = resultado?.tipo === "pregunta" ? resultado.respuesta : null;
  const primero = resultado?.tipo === "busqueda" ? resultado.filas[0]?.id : respuesta?.ids[0];
  const idActual = elegido ?? primero;

  async function consultar(tipo: Resultado["tipo"]) {
    const q = pregunta.trim();
    if (!q || ocupado || (tipo === "busqueda" && !puedeBuscar)) return;
    setOcupado(true);
    setError("");
    setAviso("");
    setResultado(null);
    setAmpliado(null);
    setElegido(undefined);
    try {
      if (tipo === "busqueda") {
        const { resultados } = await cliente.buscar.search({ q });
        const filas = resultados.filter((r) => capa === "todas" || capaDe(r, capaLocal) === capa);
        setResultado({ tipo, filas, q, capa });
      } else {
        const respuesta = await cliente.buscar.ask({ q, ...(escritorio && { recibo: true }),
          ...(escritorio && aFecha && { a_fecha: aFecha }) });
        setResultado({ tipo, q, respuesta: preguntaDeCapa(respuesta, capa, capaLocal), aFecha, capa });
      }
    } catch {
      setError(t.errorCarga);
    } finally {
      setOcupado(false);
    }
  }

  const expandir = useCallback(async (id: string) => {
    if (!puedeExpandir || !resultado || ocupado) return;
    setOcupado(true);
    setError("");
    setElegido(id);
    setAmpliado(null);
    try {
      const { texto } = await cliente.buscar.expand({ id, q: resultado.q });
      setAmpliado({ id, texto });
    } catch {
      setError(t.errorCarga);
    } finally {
      setOcupado(false);
    }
  }, [cliente, ocupado, puedeExpandir, resultado, t.errorCarga]);

  useEffect(() => {
    function alPulsar(e: globalThis.KeyboardEvent) {
      if (!idActual || !puedeExpandir || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.repeat
        || e.key.toLowerCase() !== "e" || document.querySelector('[aria-modal="true"]')) return;
      if (e.target instanceof Element && e.target.closest("input, textarea, select, [contenteditable]")) return;
      e.preventDefault();
      void expandir(idActual);
    }
    window.addEventListener("keydown", alPulsar);
    return () => window.removeEventListener("keydown", alPulsar);
  }, [expandir, idActual, puedeExpandir]);

  function alEnviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    void consultar("pregunta");
  }

  function atajo(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key !== "Enter" || e.nativeEvent.isComposing || e.repeat) return;
    e.preventDefault();
    void consultar(e.ctrlKey ? "busqueda" : "pregunta");
  }

  async function copiar(recibo: string) {
    try {
      await navigator.clipboard.writeText(recibo);
      setAviso("Recibo copiado.");
    } catch {
      setAviso("No se pudo copiar. Puedes seleccionar el recibo y copiarlo manualmente.");
    }
  }

  const recibo = respuesta?.recibo;
  const cita = recibo?.match(/^\[RECIBO\] (.+?) sha256:[0-9a-f]+ "(.*)"$/);
  const top = respuesta?.top;
  const fuente = cita?.[1] || campoTexto(top, "file");
  const linea = !cita && typeof top?.linea === "number" ? `:L${top.linea}` : "";
  const fechaFuente = campoTexto(top, "fecha") || campoTexto(top, "confirmada");
  const banda = respuesta?.banda || (respuesta?.estado === "premisa_desmentida" ? "VERIFICA" : "NO CONSTA");

  return (
    <section className="preguntas">
      <p className="preguntas-intro">Consulta tus notas y decisiones y comprueba la fuente de la respuesta.</p>
      <form className="preguntas-formulario" onSubmit={alEnviar}>
        <div className="preguntas-buscador">
          <Icono nombre="buscar" tamano={24} />
          <label htmlFor="pregunta" className="oculto">{t.preguntaEtiqueta}</label>
          <input id="pregunta" value={pregunta} onChange={(e) => setPregunta(e.target.value)} placeholder={t.preguntaEtiqueta}
            onKeyDown={atajo} maxLength={500} required autoComplete="off" />
          <button type="submit" className="primario preguntas-enviar" disabled={ocupado} aria-keyshortcuts="Enter">
            {t.preguntar}<kbd aria-hidden="true">↵</kbd>
          </button>
        </div>
        <div className="preguntas-herramientas">
          <div className="preguntas-filtros">
            <label className="preguntas-filtro"><Icono nombre="carpeta" /><span>Capa</span>
              <select value={capa} onChange={(e) => {
                const valor = e.target.value;
                if (valor === "todas" || valor === "proyecto" || valor === "privada" || valor === "equipo") setCapa(valor);
              }}>
                <option value="todas">Todas</option>
                <option value="proyecto">Proyecto</option>
                <option value="privada">Privada</option>
                <option value="equipo" disabled={modo === "air-gapped"}>Equipo</option>
              </select>
            </label>
            {escritorio && <label className="preguntas-filtro"><Icono nombre="reloj" /><span>A fecha</span>
              <input type="date" value={aFecha} onChange={(e) => setAFecha(e.target.value)} />
            </label>}
          </div>
          {puedeBuscar && <button type="button" className="fantasma preguntas-busqueda-directa" disabled={ocupado}
            aria-keyshortcuts="Control+Enter" title="Ctrl+Enter" onClick={() => void consultar("busqueda")}>
            Buscar sin abstención<kbd aria-hidden="true">Ctrl ↵</kbd>
          </button>}
        </div>
        {(!escritorio || (aFecha && puedeBuscar)) && <div className="preguntas-notas-filtro">
          {!escritorio && <p className="meta">El servidor de equipo ofrece preguntas sin recibo ni consulta a fecha.</p>}
          {aFecha && puedeBuscar && <p className="meta">A fecha se aplica al preguntar.</p>}
        </div>}
      </form>

      <div className="resultados preguntas-resultados" aria-busy={ocupado}>
        {ocupado && <p role="status" className="preguntas-cargando"><Icono nombre="buscar" />{t.cargando}</p>}
        {error && <p role="alert" className="mensaje error">{error}</p>}
        {aviso && <p role="status" className="mensaje">{aviso}</p>}
        {!resultado && !ocupado && !error && <div className="preguntas-inicio">
          <div className="preguntas-inicio-titulo">
            <h2>Cómo interpretar la respuesta</h2>
          </div>
          <div className="preguntas-guia" aria-label="Cómo interpretar una respuesta">
            <div className="preguntas-guia-firme">
              <Icono nombre="decisiones" /><span>FIRME</span><p>Una respuesta respaldada.</p>
            </div>
            <div className="preguntas-guia-verifica">
              <Icono nombre="aviso" /><span>[VERIFICA]</span><p>Necesita comprobación.</p>
            </div>
            <div className="preguntas-guia-no-consta">
              <Icono nombre="preguntas" /><span>NO CONSTA</span><p>Sin una respuesta firme.</p>
            </div>
          </div>
        </div>}
        {resultado?.tipo === "pregunta" && (
          <article className={`recibo ${BANDAS[banda]}`} aria-live="polite">
            <header className="preguntas-veredicto">
              <p className="banda">
                <Icono nombre={banda === "FIRME" ? "decisiones" : banda === "VERIFICA" ? "aviso" : "preguntas"} tamano={18} />
                <span>{banda === "VERIFICA" ? "[VERIFICA]" : banda}</span>
              </p>
              <span className="preguntas-etiqueta">Respuesta de la memoria</span>
            </header>
            <p className="preguntas-consulta">{resultado.q}</p>
            {respuesta ? (
              <>
                {(banda === "FIRME" || respuesta.texto) && (
                  <p className="respuesta">{fragmento(cita?.[2] || respuesta.pasaje || respuesta.texto || t.sinTexto)}</p>
                )}
                {banda === "FIRME" && <p className="fuente">
                  <Icono nombre="documento" />{" "}
                  {fuente && <>{fuente}{linea} · </>}
                  {fechaFuente ? <time dateTime={fechaFuente}>{fechaFuente}</time> : "Fecha de la fuente sin datos"}
                  {" · Capa "}{capaRespuesta(respuesta, capaLocal)}
                  {resultado.aFecha && <> · Consulta a {resultado.aFecha}</>}
                </p>}
                {banda !== "FIRME" && <p className="preguntas-abstencion">{respuesta.abstencion || (banda === "VERIFICA"
                  ? "El motor pide verificar esta respuesta." : "El motor no encontró una respuesta firme.")}</p>}
                {banda === "VERIFICA" && !!respuesta.candidatos?.length && <Alternativas filas={respuesta.candidatos} />}
                {banda === "NO CONSTA" && <details className="preguntas-zona">
                  <summary><span>Zona gris</span><span className="preguntas-etiqueta">Ver alternativas</span></summary>
                  <div className="preguntas-zona-contenido">
                    {respuesta.texto_zona_gris && <p>{respuesta.texto_zona_gris}</p>}
                    {!!respuesta.candidatos?.length && <Alternativas filas={respuesta.candidatos} />}
                    {!respuesta.texto_zona_gris && !respuesta.candidatos?.length && <p>Sin alternativas.</p>}
                  </div>
                </details>}
                {recibo && <div className="preguntas-prueba">
                  <div className="preguntas-prueba-cabecera">
                    <span><Icono nombre="enlace" />Recibo de la respuesta</span>
                    <button type="button" className="fantasma" onClick={() => void copiar(recibo)}>
                      <Icono nombre="documento" />Copiar recibo
                    </button>
                  </div>
                  <div className="codigo-recibo"><code>{recibo}</code></div>
                </div>}
                {primero && puedeExpandir && <div className="acciones preguntas-acciones">
                  <button type="button" className="fantasma" aria-keyshortcuts="E" disabled={ocupado}
                    onClick={() => void expandir(primero)}><Icono nombre="mas" />Expandir<kbd aria-hidden="true">E</kbd></button>
                </div>}
              </>
            ) : <p className="preguntas-abstencion">Sin respuesta en la capa {resultado.capa} entre los datos devueltos.</p>}
          </article>
        )}
        {resultado?.tipo === "busqueda" && <>
          <div className="preguntas-cabecera-busqueda"><h2>Coincidencias</h2><span>{resultado.filas.length}</span></div>
          {resultado.filas.length ? (
            <ul className="tarjetas preguntas-coincidencias">
              {resultado.filas.map((fila) => (
                <li className="tarjeta" key={fila.id}>
                  <h2>{fila.title}</h2>
                  <p>{fragmento(fila.snippet)}</p>
                  <p className="fuente"><Icono nombre="documento" />{fila.file} · Capa {capaDe(fila, capaLocal)}</p>
                  {puedeExpandir && <button type="button" className="fantasma pequeno" disabled={ocupado}
                    onClick={() => void expandir(fila.id)}><Icono nombre="mas" />Expandir {fila.title}</button>}
                </li>
              ))}
            </ul>
          ) : <p className="vacio preguntas-sin-coincidencias"><Icono nombre="buscar" tamano={24} />
            Sin coincidencias{resultado.capa !== "todas" && ` en la capa ${resultado.capa}`}.</p>}
        </>}
        {ampliado && <article className="tarjeta preguntas-ampliado" aria-live="polite">
          <h2><Icono nombre="documento" />Texto completo</h2>
          <p className="fuente">{ampliado.id}</p>
          <pre>{ampliado.texto}</pre>
        </article>}
      </div>
    </section>
  );
}

// La cita admite énfasis sin interpretar HTML, imágenes o enlaces. El recibo conserva los bytes originales.
function fragmento(texto = "") {
  return texto.split(/\*\*([^*\n]+)\*\*/g).map((parte, i) => i % 2 ? <strong key={i}>{parte}</strong> : parte);
}

function Alternativas({ filas }: { filas: Record<string, unknown>[] }) {
  return <ul className="preguntas-alternativas" aria-label="Alternativas">{filas.map((fila, i) => <li key={campoTexto(fila, "id") ?? i}>
    {fragmento(campoTexto(fila, "pasaje") || campoTexto(fila, "snippet") || campoTexto(fila, "texto")
      || campoTexto(fila, "title") || campoTexto(fila, "id"))}
  </li>)}</ul>;
}
