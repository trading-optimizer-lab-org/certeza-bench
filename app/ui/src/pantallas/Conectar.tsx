import { useEffect, useState, type FormEvent } from "react";
import type { Cliente } from "../api/cliente";
import type { Capacidades, ClienteConectar, ModoPrivacidad } from "../api/tipos";
import type { Textos } from "../i18n";
import { Icono } from "../iconos";
import "./Conectar.css";

interface Props {
  cliente: Cliente;
  t: Textos;
  modo: ModoPrivacidad | null;
  metodos: Capacidades;
}

function estadoDe(cliente: ClienteConectar, t: Textos) {
  if (cliente.accion === "igual") return t.estadosIa.conectado;
  if (cliente.estado === "no_instalado" || (!cliente.ruta && /no encuentro|no instalad|not .*installed/i.test(cliente.motivo))) {
    return t.estadosIa.no_instalado;
  }
  return cliente.ruta ? t.estadosIa.detectado : "Configuración manual";
}

function colorEstado(estado: string, t: Textos) {
  if (estado === t.estadosIa.conectado) return "verde";
  if (estado === t.estadosIa.detectado) return "azul";
  if (estado === t.estadosIa.no_instalado) return "";
  return "ambar";
}

function sePuedeAplicar(plan: ClienteConectar) {
  return (plan.accion === "crear" || plan.accion === "actualizar") && !!plan.diff;
}

const MARCAS_CLIENTE = {
  antigravity: "M4.5 19 12 4l7.5 15 M8 12.5h8 M3.5 8.5h3 M5 7v3 M18.5 4.5h3 M20 3v3",
  "claude-code": "M6 4H4v16h2 M18 4h2v16h-2 M12 7v10 M7.7 9.5l8.6 5 M7.7 14.5l8.6-5",
  "claude-desktop": "M12 2.5v6 M12 15.5v6 M2.5 12h6 M15.5 12h6 M5.3 5.3l4.2 4.2 M14.5 14.5l4.2 4.2 M5.3 18.7l4.2-4.2 M14.5 9.5l4.2-4.2 M8.4 3.2l2.3 5.5 M13.3 15.3l2.3 5.5 M3.2 15.6l5.5-2.3 M15.3 10.7l5.5-2.3",
  cline: "M8 5V3 M16 5V3 M6 6h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2z M4 11H2v4h2 M20 11h2v4h-2 M8 11v2 M16 11v2 M9 17h6",
  codex: "M12 3 5 7v8l7 4 7-4V7z M5 7l7 4 7-4 M12 11v8 M8.5 5v8l7 4 M15.5 5v8l-7 4 M5 11l7-4 7 4",
  continue: "M4 5h8l6 7-6 7H4l6-7z M14.5 5l6 7-6 7",
  cursor: "M5 3.5 19 12l-6 1.5L10 20z M5 3.5l8 10 M13 13.5l5 6",
  roo: "M4 19h8l3-4 4 1 1-5-3-2 1-5-4 3-3 1-3 6-4 5z M10 19l-1-5 M14 7l1.5 4 3.5 1 M4 19l-2 2h10 M19 16l2 3",
  vscode: "M16.5 3 22 5v14l-5.5 2L5 12l-3 3v-6l3 3z M16.5 3v18 M5 12l11.5-9 M5 12l11.5 9",
  windsurf: "M3 8h6l4 4h8 M3 12h4l4 4h10 M3 16h2l4 4h7 M9 4l4 4h8",
  zed: "M4 5h16L4 19h16 M4 9V5 M20 15v4 M8 5l-4 4 M20 15l-4 4",
} satisfies Record<ClienteConectar["cliente"], string>;

function MarcaCliente({ cliente }: { cliente: ClienteConectar["cliente"] }) {
  return (
    <svg viewBox="0 0 24 24" width="27" height="27" fill="none" stroke="currentColor"
      strokeWidth="1.55" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={MARCAS_CLIENTE[cliente]} />
    </svg>
  );
}

function IndicadorEstado({ color }: { color: string }) {
  return (
    <svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor"
      strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {color === "verde" ? <path d="m3.5 8 3 3 6-6" />
        : color === "azul" ? <><circle cx="8" cy="8" r="4.5" /><circle cx="8" cy="8" r="1" fill="currentColor" stroke="none" /></>
        : color === "ambar" ? <path d="m5 4-4 4 4 4 M11 4l4 4-4 4" />
        : <><circle cx="8" cy="8" r="5" /><path d="M5.5 8h5" /></>}
    </svg>
  );
}

export function Conectar({ cliente, t, modo, metodos }: Props) {
  const [clientes, setClientes] = useState<ClienteConectar[] | null>(null);
  const [alcance, setAlcance] = useState<ClienteConectar["alcance"] | "">("");
  const [preview, setPreview] = useState<ClienteConectar>();
  const [respaldo, setRespaldo] = useState("");
  const [mensaje, setMensaje] = useState("");
  const [error, setError] = useState("");
  const [ocupado, setOcupado] = useState(false);
  const puedeAplicar = metodos?.includes("conectar.aplicar");
  const puedeRestaurar = metodos?.includes("conectar.restaurar");
  const conectados = clientes?.filter((c) => c.accion === "igual").length ?? 0;

  useEffect(() => {
    let vivo = true;
    cliente.conectar.detectar(alcance ? { alcance } : {}).then(({ clientes }) => {
      if (vivo) setClientes(clientes);
    }).catch(() => { if (vivo) setError(t.errorCarga); });
    return () => { vivo = false; };
  }, [alcance, cliente, t.errorCarga]);

  async function recargar() {
    try {
      const { clientes } = await cliente.conectar.detectar(alcance ? { alcance } : {});
      setClientes(clientes);
    } catch {
      setError("El motor no pudo volver a detectar los clientes.");
    }
  }

  async function aplicar() {
    if (!puedeAplicar || ocupado || !preview || !sePuedeAplicar(preview)) return;
    setOcupado(true);
    setError("");
    setMensaje("");
    try {
      const { clientes } = await cliente.conectar.detectar({ alcance: preview.alcance });
      const vigente = clientes.find((c) => c.cliente === preview.cliente);
      if (!vigente || vigente.diff !== preview.diff || vigente.accion !== preview.accion
        || vigente.ruta !== preview.ruta || vigente.alcance !== preview.alcance) {
        setPreview(vigente);
        setError("La configuración ha cambiado. Revisa la vista previa actualizada antes de aplicar.");
        await recargar();
        return;
      }
      const resultado = await cliente.conectar.aplicar({ clientes: [preview.cliente], alcance: preview.alcance });
      if (resultado.respaldo) setRespaldo(resultado.respaldo);
      setMensaje(resultado.aplicado ? `Cambios aplicados en ${preview.nombre}.` : "El motor no aplicó cambios.");
      setPreview(undefined);
      await recargar();
    } catch {
      setError(t.errorCarga);
    } finally {
      setOcupado(false);
    }
  }

  async function restaurar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const ref = respaldo.trim();
    if (!puedeRestaurar || ocupado || !ref) return;
    setOcupado(true);
    setError("");
    setMensaje("");
    try {
      const resultado = await cliente.conectar.restaurar({ respaldo: ref });
      if (!resultado.ok) {
        setError("El motor no pudo restaurar la copia previa.");
        return;
      }
      setRespaldo("");
      setPreview(undefined);
      setMensaje("Copia previa restaurada.");
      await recargar();
    } catch {
      setError(t.errorCarga);
    } finally {
      setOcupado(false);
    }
  }

  return (
    <section className="conectar-contenido">
      <div className="conectar-cabecera">
        <p className="meta">
          {modo === "air-gapped"
            ? "Los cambios de configuración MCP se realizan en este equipo."
            : "Revisa el diff exacto de cada cliente antes de aplicar."}
        </p>
        <label className="conectar-alcance"><span><Icono nombre="carpeta" tamano={14} />Alcance de configuración</span>
          <select value={alcance} disabled={ocupado} onChange={(e) => {
            const nuevo = e.target.value;
            if (nuevo !== "" && nuevo !== "usuario" && nuevo !== "proyecto") return;
            setClientes(null);
            setPreview(undefined);
            setError("");
            setAlcance(nuevo);
          }}>
            <option value="">Según cada cliente</option>
            <option value="usuario">Usuario</option>
            <option value="proyecto">Proyecto</option>
          </select>
        </label>
      </div>
      {error && <p className="mensaje error" role="alert">{error}</p>}
      {mensaje && <p className="mensaje" role="status">{mensaje}</p>}
      {!clientes && !error && <p role="status" className="meta">{t.cargando}</p>}
      {clientes && (clientes.length ? (
        <>
        <div className="conectar-inventario">
          <p>{clientes.length} {clientes.length === 1 ? "cliente" : "clientes"}</p>
          <span><span className="conectar-punto" aria-hidden="true" />{conectados} {conectados === 1 ? "conectado" : "conectados"}</span>
        </div>
        <ul className="rejilla-ias">
          {clientes.map((c) => {
            const abierta = preview?.cliente === c.cliente;
            const estado = estadoDe(c, t);
            const color = colorEstado(estado, t);
            return (
              <li className={abierta ? "tarjeta tarjeta-ia abierta" : "tarjeta tarjeta-ia"} key={c.cliente}>
                <div className="ia-resumen">
                  <div className="cabeza-ia">
                    <span className={`marca-ia marca-${c.cliente}`}><MarcaCliente cliente={c.cliente} /></span>
                    <h2>{c.nombre}</h2>
                  </div>
                  <div className="ia-metadatos">
                    <span className={`estado-ia ${color || "ausente"}`}><IndicadorEstado color={color} />{estado}</span>
                    <span className="ia-alcance">Alcance · {c.alcance}</span>
                  </div>
                  <div className="ia-detalles">
                    {c.ruta && <p className="fuente" title={c.ruta}><Icono nombre="documento" tamano={13} /><span>{c.ruta}</span></p>}
                    {c.motivo && <p className="motivo">{c.motivo}</p>}
                    {c.avisos.map((aviso, i) => <p className="alerta-datos" key={i}><Icono nombre="aviso" tamano={14} />{aviso}</p>)}
                  </div>
                  {(c.diff || c.accion === "imprimir") && <div className="acciones ia-acciones">
                    <button type="button" className="pequeno" disabled={ocupado} aria-expanded={abierta}
                      aria-controls={abierta ? `vista-ia-${c.cliente}` : undefined}
                      onClick={() => setPreview(abierta ? undefined : c)}>
                      <Icono nombre="documento" tamano={14} />Vista previa de {c.nombre}
                      <svg className="ia-flecha" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor"
                        strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d="M3 8h10 M9 4l4 4-4 4" /></svg>
                    </button>
                  </div>}
                </div>
                {abierta && preview && <section className="vista-ia" id={`vista-ia-${c.cliente}`} aria-label={`Vista previa de ${c.nombre}`}>
                  <div className="vista-ia-cabecera">
                    <h3>{preview.diff ? "Diff exacto" : "Fragmento de configuración manual"}</h3>
                    <button type="button" className="vista-ia-cerrar" aria-label="Cerrar vista previa" disabled={ocupado} onClick={() => setPreview(undefined)}>
                      <svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.5"
                        strokeLinecap="round" aria-hidden="true" focusable="false"><path d="m4 4 8 8 M12 4l-8 8" /></svg>
                    </button>
                  </div>
                  <div className="diff">
                    <div className="diff-cabecera">
                      <svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.4"
                        strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d="m3 4 4 4-4 4 M9 12h4" /></svg>
                      <span title={preview.ruta || preview.nombre}>{preview.ruta || preview.nombre}</span>
                      <span className="diff-lectura">Solo lectura</span>
                    </div>
                    <pre tabIndex={0}>{preview.diff ? <LineasDiff texto={preview.diff} /> : preview.fragmento}</pre>
                  </div>
                  {puedeAplicar && sePuedeAplicar(preview) && (
                    <div className="vista-ia-acciones">
                      <span><Icono nombre="privacidad" tamano={14} />Con copia previa</span>
                      <button type="button" className="primario" disabled={ocupado} onClick={() => void aplicar()}><Icono nombre="conectar" tamano={15} />Aplicar cambios</button>
                    </div>
                  )}
                </section>}
              </li>
            );
          })}
        </ul>
        </>
      ) : <p className="vacio">{t.conectarVacio}</p>)}
      {puedeRestaurar && <form onSubmit={restaurar} className="tarjeta restaurar">
        <div className="restaurar-titulo">
          <svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.6"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d="M4 10a8 8 0 1 1 1 8 M4 4v6h6" /></svg>
          <h3>Deshacer un cambio</h3>
        </div>
        <div className="fila-formulario">
          <label>ID de la copia previa{" "}
            <input value={respaldo} disabled={ocupado} onChange={(e) => setRespaldo(e.target.value)}
              maxLength={128} required autoComplete="off" />
          </label>
          <button type="submit" disabled={ocupado || !respaldo.trim()}>Restaurar copia previa</button>
        </div>
      </form>}
    </section>
  );
}

function claseLinea(linea: string) {
  if (linea.startsWith("+++") || linea.startsWith("---") || linea.startsWith("@@")) return "cabeza";
  if (linea.startsWith("+")) return "mas";
  if (linea.startsWith("-")) return "menos";
  return undefined;
}

// Cada línea va en su propio trozo para colorearla; el texto sigue siendo el diff exacto, byte a byte.
function LineasDiff({ texto }: { texto: string }) {
  const lineas = texto.split("\n");
  return <>{lineas.map((linea, i) => (
    <span key={i} className={claseLinea(linea)}>{linea}{i < lineas.length - 1 ? "\n" : ""}</span>
  ))}</>;
}
