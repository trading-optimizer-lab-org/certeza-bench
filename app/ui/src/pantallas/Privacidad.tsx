import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import type { Cliente } from "../api/cliente";
import {
  ErrorApp, NIVEL_PRIVACIDAD, campoTexto, esModoPrivacidad,
  type Acceso, type Capacidades, type ClienteBorrarResult, type InformeAepdResult,
  type ModoPrivacidad, type PrivacidadEstadoResult,
} from "../api/tipos";
import type { Textos } from "../i18n";
import "./Privacidad.css";

interface Props {
  cliente: Cliente;
  modo: ModoPrivacidad | null;
  metodos: Capacidades;
  t: Textos;
  onModo: (modo: ModoPrivacidad) => void;
}

const MODOS: ModoPrivacidad[] = ["air-gapped", "privado", "equipo"];
const NIVEL_ACTUAL = "Activo";
const HUELLA = /^(?:sha256:)?([a-f0-9]{64})$/i;

const TRAZOS_CONFIANZA = {
  "air-gapped": "M8 3H5a2 2 0 0 0-2 2v3 M16 3h3a2 2 0 0 1 2 2v3 M21 16v3a2 2 0 0 1-2 2h-3 M8 21H5a2 2 0 0 1-2-2v-3 M9 11V9a3 3 0 0 1 6 0v2 M8 11h8v6H8z M12 14v.5",
  privado: "M12 3 4.5 6v5.5c0 4.8 7.5 9.5 7.5 9.5s7.5-4.7 7.5-9.5V6z M8.5 11.8l2.4 2.4 4.6-4.6",
  equipo: "M16.5 21v-2a4 4 0 0 0-4-4h-5a4 4 0 0 0-4 4v2 M13.5 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0z M17 4.5a3.5 3.5 0 0 1 0 6.7 M20.5 21v-2a4 4 0 0 0-3-3.9",
  registro: "M8 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2h-2 M8 2h8v4H8z M8 11h8 M8 15h5",
  informe: "M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z M14 3v6h6 M8 13h8 M8 17h5",
  clave: "M21 7a5 5 0 1 0-9.6 2L3 17.5V21h3.5v-2.5H9V16h2.5l4-4.1A5 5 0 0 0 21 7z M17.5 6.5h.01",
  borrar: "M3.5 6h17 M9 6V3h6v3 M6 6l1 15h10l1-15 M10 10v7 M14 10v7",
  flecha: "M5 12h14 M14 7l5 5-5 5",
  comprobar: "M5 12l4.5 4.5L19 7",
  desplegar: "M6 9l6 6 6-6",
} as const;

function IconoConfianza({ nombre, tamano = 20 }: { nombre: keyof typeof TRAZOS_CONFIANZA; tamano?: number }) {
  return <svg className="privacidad-icono" width={tamano} height={tamano} viewBox="0 0 24 24"
    fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"
    aria-hidden="true" focusable="false"><path d={TRAZOS_CONFIANZA[nombre]} /></svg>;
}

function Dialogo({ nombre, onCancelar, children }: { nombre: string; onCancelar: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialogo = ref.current;
    if (!dialogo) return;
    const anterior = document.activeElement;
    if (typeof dialogo.showModal === "function") dialogo.showModal();
    else dialogo.open = true;
    return () => {
      if (typeof dialogo.close === "function") dialogo.close();
      if (anterior instanceof HTMLElement) anterior.focus();
    };
  }, []);

  return <dialog ref={ref} className="privacidad-dialogo" aria-label={nombre} aria-modal="true" onCancel={(e) => {
    e.preventDefault();
    onCancelar();
  }}>
    <h2>{nombre}</h2>
    {children}
  </dialog>;
}

export function Privacidad({ cliente, modo, metodos, t, onModo }: Props) {
  const [estado, setEstado] = useState<PrivacidadEstadoResult>();
  const [accesos, setAccesos] = useState<Acceso[]>();
  const [confirmacion, setConfirmacion] = useState<ModoPrivacidad>();
  const [fijando, setFijando] = useState(false);
  const [errorModo, setErrorModo] = useState("");
  const [estadoNoDisponible, setEstadoNoDisponible] = useState(false);
  const [errorAccesos, setErrorAccesos] = useState(false);
  const [informe, setInforme] = useState<InformeAepdResult>();
  const [generando, setGenerando] = useState(false);
  const [errorInforme, setErrorInforme] = useState(false);
  const puedeVerAccesos = metodos?.includes("accesos.listar");
  const puedeFijar = metodos?.includes("privacidad.fijar");
  const actual = estado?.modo ?? modo;

  useEffect(() => {
    let vivo = true;
    cliente.privacidad.estado().then((r) => {
      if (!vivo) return;
      setEstado(r);
      onModo(r.modo);
    }).catch(() => { if (vivo) setEstadoNoDisponible(true); });
    if (puedeVerAccesos) {
      cliente.accesos.listar({ limite: 100 }).then((r) => {
        if (vivo) setAccesos(r.accesos);
      }).catch(() => { if (vivo) setErrorAccesos(true); });
    }
    return () => { vivo = false; };
  }, [cliente, onModo, puedeVerAccesos]);

  async function fijar(nuevo: ModoPrivacidad, confirmarBajada: boolean) {
    if (fijando) return;
    setFijando(true);
    setErrorModo("");
    try {
      const { modo_efectivo, privacidad } = await cliente.privacidad.fijar({
        modo: nuevo, ...(confirmarBajada && { confirmar_bajada: true }),
      });
      setConfirmacion(undefined);
      setEstado(undefined);
      setInforme(undefined);
      onModo(modo_efectivo);
      setErrorModo("");
      setEstadoNoDisponible(false);
      try {
        const r = await cliente.privacidad.estado();
        setEstado(r);
        onModo(r.modo);
      } catch {
        setEstadoNoDisponible(true);
      }
      if (privacidad !== modo_efectivo) setErrorModo(`El modo efectivo sigue siendo ${modo_efectivo}.`);
    } catch (error) {
      if (error instanceof ErrorApp && error.codigo === "CONFIRMACION_NECESARIA") setConfirmacion(nuevo);
      else setErrorModo(t.errorCarga);
    } finally {
      setFijando(false);
    }
  }

  function elegir(valor: string) {
    if (!esModoPrivacidad(valor) || !actual || valor === actual) return;
    if (NIVEL_PRIVACIDAD[valor] < NIVEL_PRIVACIDAD[actual]) setConfirmacion(valor);
    else void fijar(valor, false);
  }

  async function generarInforme() {
    if (generando) return;
    setGenerando(true);
    setErrorInforme(false);
    setInforme(undefined);
    try {
      setInforme(await cliente.informe.aepd());
    } catch {
      setErrorInforme(true);
    } finally {
      setGenerando(false);
    }
  }

  const bloqueado = !actual || !puedeFijar || fijando || !!confirmacion;

  return (
    <section className="privacidad-contenido">
      <section className="privacidad-control" aria-labelledby="privacidad-modos-titulo">
        <div className="privacidad-cabecera">
          <div>
            <h2 id="privacidad-modos-titulo">Modo de privacidad</h2>
            <p className="privacidad-descripcion">Elige hasta dónde llega tu memoria.</p>
          </div>
          <div className="privacidad-selector">
            <label>Modo efectivo{" "}
              <select value={actual ?? ""} disabled={bloqueado} onChange={(e) => elegir(e.target.value)}>
                {!actual && <option value="">{t.privacidadDesconocida}</option>}
                {MODOS.map((m) => <option key={m} value={m}>{t.modosPrivacidad[m]}</option>)}
              </select>
            </label>
          </div>
        </div>
        <div className="privacidad-modos">
          {MODOS.map((m) => (
            <button key={m} type="button" className="privacidad-modo" aria-pressed={actual === m} disabled={bloqueado}
              onClick={() => elegir(m)}>
              <span className="privacidad-modo-superior">
                <span className="privacidad-modo-icono"><IconoConfianza nombre={m} tamano={27} /></span>
                {actual === m && <span className="privacidad-activo"><IconoConfianza nombre="comprobar" tamano={12} />{NIVEL_ACTUAL}</span>}
              </span>
              <span className="privacidad-modo-nombre">{t.modosPrivacidad[m]}</span>
              <span className="privacidad-modo-descripcion">{t.modosExplicacion[m]}</span>
            </button>
          ))}
        </div>
        {estado && <p className={`privacidad-origen${estado.guarda_activa ? " guarda-activa" : ""}`}><IconoConfianza nombre="privado" tamano={15} />
          Origen · {estado.origen} · Guarda {estado.guarda_activa ? "activa" : "inactiva"}
        </p>}
        {estadoNoDisponible && <p role="alert" className="mensaje error">El detalle de privacidad no está disponible.</p>}
        {errorModo && !confirmacion && <p role="alert" className="mensaje error">{errorModo}</p>}
      </section>
      {confirmacion && <Dialogo nombre="Confirmar bajada de privacidad" onCancelar={() => {
        if (!fijando) setConfirmacion(undefined);
      }}>
        <p>Vas a pasar de <strong>{actual}</strong> a <strong>{confirmacion}</strong>.</p>
        <p className="meta">{t.modosExplicacion[confirmacion]}</p>
        <div className="acciones">
          <button type="button" disabled={fijando} onClick={() => setConfirmacion(undefined)}>Cancelar</button>
          <button type="button" className="peligro" disabled={fijando} onClick={() => void fijar(confirmacion, true)}>Confirmar bajada</button>
        </div>
        {errorModo && <p role="alert">{errorModo}</p>}
      </Dialogo>}

      {puedeVerAccesos && <section className="privacidad-registro" aria-labelledby="privacidad-accesos-titulo">
        <div className="privacidad-cabecera">
          <div className="privacidad-titulo-icono">
            <IconoConfianza nombre="registro" />
            <h2 id="privacidad-accesos-titulo">Registro de accesos MCP</h2>
          </div>
          {accesos && <span className="privacidad-recuento">{accesos.length} {accesos.length === 1 ? "acceso" : "accesos"}</span>}
        </div>
        {errorAccesos && <p role="alert" className="mensaje error">{t.errorCarga}</p>}
        {!accesos && !errorAccesos && <p role="status" className="meta">{t.cargando}</p>}
        {accesos && (accesos.length ? (
          <div className="privacidad-tabla">
            <table aria-label="Registro de accesos MCP">
              <thead><tr><th>Cliente</th><th>Herramienta</th><th>Fecha (UTC)</th><th>Huella SHA-256</th></tr></thead>
              <tbody>{accesos.map((a, i) => <tr key={i}>
                <td data-etiqueta="Cliente"><span className="privacidad-cliente">{a.cliente}</span></td>
                <td data-etiqueta="Herramienta"><span className="privacidad-herramienta">{a.herramienta}</span></td>
                <td data-etiqueta="Fecha (UTC)"><time dateTime={a.ts}>{a.ts.replace("T", " · ").replace(/Z$/, "")}</time></td>
                <td data-etiqueta="Huella SHA-256"><code className="privacidad-huella" title={HUELLA.exec(a.huella)?.[1]}>{HUELLA.exec(a.huella)?.[1] ?? "Sin huella válida"}</code></td>
              </tr>)}</tbody>
            </table>
          </div>
        ) : <p className="vacio">No hay accesos registrados.</p>)}
      </section>}

      <div className="privacidad-utilidades">
        {metodos?.includes("informe.aepd") && <section className="privacidad-ficha">
          <span className="privacidad-ficha-icono"><IconoConfianza nombre="informe" tamano={24} /></span>
          <h2>Informe AEPD</h2>
          <p className="privacidad-descripcion">Resumen de lo que tu memoria guarda y de dónde sale cada dato.</p>
          <button type="button" className="primario privacidad-informe-boton" disabled={generando || fijando} onClick={() => void generarInforme()}>
            ¿Qué sabe tu IA?<IconoConfianza nombre="flecha" tamano={16} />
          </button>
          {generando && <p role="status" className="meta">{t.cargando}</p>}
          {errorInforme && <p role="alert">{t.errorCarga}</p>}
          {informe && <article className="privacidad-informe-resultado">
            <pre className="privacidad-documento">{informe.texto}</pre>
            <h3>Fuentes</h3>
            <ul>{informe.fuentes.map((fuente, i) => <li key={i}><code>{fuente}</code></li>)}</ul>
          </article>}
        </section>}

        <section className="privacidad-ficha privacidad-recuperacion">
          <span className="privacidad-ficha-icono"><IconoConfianza nombre="clave" tamano={24} /></span>
          <h2>Nube y recuperación</h2>
          <p className="privacidad-descripcion">Guarda tus 24 palabras fuera de la nube, en un lugar que controles.</p>
          <details>
            <summary><span>Kit de 24 palabras y rotación MEM3</span><IconoConfianza nombre="desplegar" tamano={15} /></summary>
            <ol>
              <li>Ejecuta <code>certeza clave kit</code> en un terminal local para obtener el kit de recuperación.</li>
              <li>Guarda las 24 palabras fuera de la nube, en un lugar que controles.</li>
              <li>Para rotar la clave maestra de MEM3, ejecuta <code>certeza nube rotar-clave</code> desde el terminal.</li>
              <li>Cuando termine, genera un kit nuevo con <code>certeza clave kit</code>. La rotación invalida el kit anterior.</li>
            </ol>
            {actual === "air-gapped" && <p className="alerta-datos">La rotación de la nube está bloqueada en el modo air-gapped.</p>}
          </details>
        </section>
      </div>
      {metodos?.includes("cliente.borrar") && <BorrarCliente cliente={cliente} t={t} />}
    </section>
  );
}


type Borrado =
  | { paso: "simulacion"; resultado: ClienteBorrarResult }
  | { paso: "confirmacion"; resultado: ClienteBorrarResult }
  | { paso: "certificado"; resultado: ClienteBorrarResult; huella?: string; huellaCalculada?: string };

function ordenarJson(valor: unknown): unknown {
  if (Array.isArray(valor)) return valor.map(ordenarJson);
  if (valor && typeof valor === "object") {
    return Object.fromEntries(Object.entries(valor).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)
      .map(([k, v]) => [k, ordenarJson(v)]));
  }
  return valor;
}

async function huellaDatos(datos: Record<string, unknown> | undefined) {
  if (!datos) return;
  const bytes = new TextEncoder().encode(JSON.stringify(ordenarJson(datos)));
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function BorrarCliente({ cliente, t }: Pick<Props, "cliente" | "t">) {
  const [id, setId] = useState("");
  const [confirmacion, setConfirmacion] = useState("");
  const [borrado, setBorrado] = useState<Borrado>();
  const [ocupado, setOcupado] = useState(false);
  const [error, setError] = useState("");

  async function simular(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const identificador = id.trim();
    if (!identificador || ocupado) return;
    setOcupado(true);
    setError("");
    setBorrado(undefined);
    try {
      const resultado = await cliente.cliente.borrar({ cliente: identificador, simular: true });
      if (resultado.codigo !== 0 || resultado.cliente !== identificador || !resultado.inventario) {
        setError(resultado.detalle || "La simulación no devolvió un inventario para este cliente.");
        return;
      }
      setBorrado({ paso: "simulacion", resultado });
    } catch {
      setError(t.errorCarga);
    } finally {
      setOcupado(false);
    }
  }

  async function borrar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (ocupado || borrado?.paso !== "confirmacion" || confirmacion !== borrado.resultado.cliente) return;
    setOcupado(true);
    setError("");
    try {
      const resultado = await cliente.cliente.borrar({ cliente: confirmacion, simular: false, confirmar: confirmacion });
      if (resultado.cliente !== confirmacion || !(resultado.certificado || resultado.certificado_datos)) {
        setBorrado(undefined);
        setError(resultado.detalle || "El motor no devolvió un certificado. Revisa el inventario antes de reintentar.");
        return;
      }
      const huella = HUELLA.exec(campoTexto(resultado.certificado_datos, "huella_sha256") ?? "")?.[1];
      const huellaCalculada = huella ? undefined : await huellaDatos(resultado.certificado_datos).catch(() => undefined);
      setBorrado({ paso: "certificado", resultado, huella, huellaCalculada });
      setConfirmacion("");
    } catch {
      setBorrado(undefined);
      setError("No se pudo confirmar el resultado del borrado. Vuelve a simular para revisar el inventario.");
    } finally {
      setOcupado(false);
    }
  }

  const paso = !borrado ? 1 : borrado.paso === "simulacion" ? 2 : 3;
  const terminado = borrado?.paso === "certificado";

  return <section className="privacidad-borrado" aria-labelledby="privacidad-borrar-titulo">
    <div className="privacidad-borrado-cabecera">
      <div>
        <div className="privacidad-titulo-icono">
          <IconoConfianza nombre="borrar" />
          <h2 id="privacidad-borrar-titulo">Borrar cliente</h2>
        </div>
        <p className="privacidad-descripcion">Revisa el inventario antes de autorizar un borrado.</p>
      </div>
      <ol className="privacidad-pasos" aria-label="Progreso del borrado">
        {["Simular", "Revisar", "Borrar"].map((nombre, i) => <li key={nombre}
          className={terminado || i + 1 < paso ? "completado" : i + 1 === paso ? "actual" : ""}
          aria-current={!terminado && i + 1 === paso ? "step" : undefined}>
          <span className="privacidad-paso-numero" aria-hidden="true">
            {terminado || i + 1 < paso ? <IconoConfianza nombre="comprobar" tamano={13} /> : i + 1}
          </span>
          <span>{nombre}</span>
        </li>)}
      </ol>
    </div>
    <form onSubmit={simular} className="privacidad-borrado-formulario">
      <label>ID del cliente <input value={id} onChange={(e) => {
        setId(e.target.value);
        setBorrado(undefined);
        setError("");
      }} maxLength={64} required disabled={ocupado} autoComplete="off" /></label>
      <button type="submit" disabled={ocupado || !id.trim()}>Simular borrado<IconoConfianza nombre="flecha" tamano={15} /></button>
    </form>
    {ocupado && <p role="status" className="meta">{t.cargando}</p>}
    {error && <p role="alert">{error}</p>}
    {borrado?.paso === "simulacion" && <article className="privacidad-inventario">
      <h3>Inventario de {borrado.resultado.cliente}</h3>
      <pre className="privacidad-documento">{JSON.stringify(borrado.resultado.inventario, null, 2)}</pre>
      <button type="button" onClick={() => {
        setConfirmacion("");
        setBorrado({ paso: "confirmacion", resultado: borrado.resultado });
      }}>He revisado el inventario<IconoConfianza nombre="flecha" tamano={15} /></button>
    </article>}
    {borrado?.paso === "confirmacion" && <Dialogo nombre="Confirmar borrado de cliente" onCancelar={() => {
      if (!ocupado) setBorrado({ paso: "simulacion", resultado: borrado.resultado });
    }}>
      <p>Escribe <strong>{borrado.resultado.cliente}</strong> para autorizar el borrado definitivo.</p>
      <form onSubmit={borrar}>
        <label>Confirma el ID del cliente <input value={confirmacion} onChange={(e) => setConfirmacion(e.target.value)}
          required maxLength={64} autoComplete="off" disabled={ocupado} /></label>
        <div className="acciones">
          <button type="button" disabled={ocupado}
            onClick={() => setBorrado({ paso: "simulacion", resultado: borrado.resultado })}>Cancelar</button>
          <button type="submit" className="peligro" disabled={ocupado || confirmacion !== borrado.resultado.cliente}>Borrar definitivamente</button>
        </div>
      </form>
    </Dialogo>}
    {borrado?.paso === "certificado" && <article className="privacidad-certificado" aria-live="polite">
      <div className="privacidad-titulo-icono"><IconoConfianza nombre="comprobar" /><h3>Certificado de borrado</h3></div>
      {borrado.resultado.codigo !== 0 && <p role="alert">El motor informó de incidencias durante el borrado.</p>}
      {borrado.resultado.certificado && <p>{borrado.resultado.certificado}</p>}
      {borrado.huella && <p>SHA-256 · <code>{borrado.huella}</code></p>}
      {borrado.huellaCalculada && <p>SHA-256 de los datos recibidos · <code>{borrado.huellaCalculada}</code></p>}
      {!borrado.huella && !borrado.huellaCalculada && <p>Huella SHA-256 no disponible.</p>}
      {campoTexto(borrado.resultado.certificado_datos, "garantia") && (
        <p>Garantía declarada · {campoTexto(borrado.resultado.certificado_datos, "garantia")}</p>
      )}
    </article>}
  </section>;
}
