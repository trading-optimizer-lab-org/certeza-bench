import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import type { Cliente } from "../api/cliente";
import {
  ErrorApp, NIVEL_PRIVACIDAD, campoTexto, esModoPrivacidad,
  type Acceso, type Capacidades, type ClienteBorrarResult, type InformeAepdResult,
  type ModoPrivacidad, type PrivacidadEstadoResult,
} from "../api/tipos";
import type { Textos } from "../i18n";

interface Props {
  cliente: Cliente;
  modo: ModoPrivacidad | null;
  metodos: Capacidades;
  t: Textos;
  onModo: (modo: ModoPrivacidad) => void;
}

const MODOS: ModoPrivacidad[] = ["air-gapped", "privado", "equipo"];
const HUELLA = /^(?:sha256:)?([a-f0-9]{64})$/i;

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

  return <dialog ref={ref} aria-label={nombre} aria-modal="true" onCancel={(e) => {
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

  return (
    <section>
      <h2>Modo de privacidad</h2>
      <label>Modo efectivo{" "}
        <select value={actual ?? ""} disabled={!actual || !puedeFijar || fijando || !!confirmacion}
          onChange={(e) => elegir(e.target.value)}>
          {!actual && <option value="">{t.privacidadDesconocida}</option>}
          {MODOS.map((m) => <option key={m} value={m}>{t.modosPrivacidad[m]}</option>)}
        </select>
      </label>
      {actual && <p>{t.modosExplicacion[actual]}</p>}
      {estado && <p className="meta">Origen · {estado.origen} · Guarda {estado.guarda_activa ? "activa" : "inactiva"}</p>}
      {estadoNoDisponible && <p role="alert" className="aviso">El detalle de privacidad no está disponible.</p>}
      {errorModo && !confirmacion && <p role="alert">{errorModo}</p>}
      {confirmacion && <Dialogo nombre="Confirmar bajada de privacidad" onCancelar={() => {
        if (!fijando) setConfirmacion(undefined);
      }}>
        <p>Vas a pasar de <strong>{actual}</strong> a <strong>{confirmacion}</strong>.</p>
        <p>{t.modosExplicacion[confirmacion]}</p>
        <button type="button" disabled={fijando} onClick={() => setConfirmacion(undefined)}>Cancelar</button>{" "}
        <button type="button" disabled={fijando} onClick={() => void fijar(confirmacion, true)}>Confirmar bajada</button>
        {errorModo && <p role="alert">{errorModo}</p>}
      </Dialogo>}

      {puedeVerAccesos && <section>
        <h2>Registro de accesos MCP</h2>
        {errorAccesos && <p role="alert">{t.errorCarga}</p>}
        {!accesos && !errorAccesos && <p role="status">{t.cargando}</p>}
        {accesos && (accesos.length ? (
          <div style={{ overflowX: "auto" }}>
            <table aria-label="Registro de accesos MCP">
              <thead><tr><th>Cliente</th><th>Herramienta</th><th>Fecha (UTC)</th><th>Huella SHA-256</th></tr></thead>
              <tbody>{accesos.map((a, i) => <tr key={i}>
                <td>{a.cliente}</td>
                <td>{a.herramienta}</td>
                <td><time dateTime={a.ts}>{a.ts}</time></td>
                <td><code>{HUELLA.exec(a.huella)?.[1] ?? "Sin huella válida"}</code></td>
              </tr>)}</tbody>
            </table>
          </div>
        ) : <p className="vacio">No hay accesos registrados.</p>)}
      </section>}

      <section>
        <h2>Nube y recuperación</h2>
        <details className="tarjeta">
          <summary>Kit de 24 palabras y rotación MEM3</summary>
          <ol>
            <li>Ejecuta <code>certeza clave kit</code> en un terminal local para obtener el kit de recuperación.</li>
            <li>Guarda las 24 palabras fuera de la nube, en un lugar que controles.</li>
            <li>Para rotar la clave maestra de MEM3, ejecuta <code>certeza nube rotar-clave</code> desde el terminal.</li>
            <li>Cuando termine, genera un kit nuevo con <code>certeza clave kit</code>. La rotación invalida el kit anterior.</li>
          </ol>
          {actual === "air-gapped" && <p>La rotación de la nube está bloqueada en el modo air-gapped.</p>}
        </details>
      </section>

      {metodos?.includes("cliente.borrar") && <BorrarCliente cliente={cliente} t={t} />}
      {metodos?.includes("informe.aepd") && <section>
        <h2>Informe AEPD</h2>
        <button type="button" disabled={generando || fijando} onClick={() => void generarInforme()}>¿Qué sabe tu IA?</button>
        {generando && <p role="status">{t.cargando}</p>}
        {errorInforme && <p role="alert">{t.errorCarga}</p>}
        {informe && <article className="tarjeta">
          <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{informe.texto}</pre>
          <h3>Fuentes</h3>
          <ul>{informe.fuentes.map((fuente, i) => <li key={i}>{fuente}</li>)}</ul>
        </article>}
      </section>}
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

  return <section>
    <h2>Borrar cliente</h2>
    <form onSubmit={simular}>
      <label>ID del cliente <input value={id} onChange={(e) => {
        setId(e.target.value);
        setBorrado(undefined);
        setError("");
      }} maxLength={64} required disabled={ocupado} autoComplete="off" /></label>{" "}
      <button type="submit" disabled={ocupado || !id.trim()}>Simular borrado</button>
    </form>
    {ocupado && <p role="status">{t.cargando}</p>}
    {error && <p role="alert">{error}</p>}
    {borrado?.paso === "simulacion" && <article className="tarjeta">
      <h3>Inventario de {borrado.resultado.cliente}</h3>
      <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(borrado.resultado.inventario, null, 2)}</pre>
      <button type="button" onClick={() => {
        setConfirmacion("");
        setBorrado({ paso: "confirmacion", resultado: borrado.resultado });
      }}>He revisado el inventario</button>
    </article>}
    {borrado?.paso === "confirmacion" && <Dialogo nombre="Confirmar borrado de cliente" onCancelar={() => {
      if (!ocupado) setBorrado({ paso: "simulacion", resultado: borrado.resultado });
    }}>
      <p>Escribe <strong>{borrado.resultado.cliente}</strong> para autorizar el borrado definitivo.</p>
      <form onSubmit={borrar}>
        <label>Confirma el ID del cliente <input value={confirmacion} onChange={(e) => setConfirmacion(e.target.value)}
          required maxLength={64} autoComplete="off" disabled={ocupado} /></label>
        <p>
          <button type="button" disabled={ocupado}
            onClick={() => setBorrado({ paso: "simulacion", resultado: borrado.resultado })}>Cancelar</button>{" "}
          <button type="submit" disabled={ocupado || confirmacion !== borrado.resultado.cliente}>Borrar definitivamente</button>
        </p>
      </form>
    </Dialogo>}
    {borrado?.paso === "certificado" && <article className="tarjeta" aria-live="polite">
      <h3>Certificado de borrado</h3>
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
