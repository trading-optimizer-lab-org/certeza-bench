import { useEffect, useState, type FormEvent } from "react";
import type { Cliente } from "../api/cliente";
import type { Capacidades, ClienteConectar, ModoPrivacidad } from "../api/tipos";
import type { Textos } from "../i18n";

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

function sePuedeAplicar(plan: ClienteConectar) {
  return (plan.accion === "crear" || plan.accion === "actualizar") && !!plan.diff;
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
    <section>
      {modo === "air-gapped" && <p className="meta">Los cambios de configuración MCP se realizan en este equipo.</p>}
      <p><label>Alcance de configuración{" "}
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
      </label></p>
      {error && <p className="aviso" role="alert">{error}</p>}
      {mensaje && <p role="status">{mensaje}</p>}
      {!clientes && !error && <p role="status">{t.cargando}</p>}
      {clientes && (clientes.length ? (
        <ul className="tarjetas">
          {clientes.map((c) => (
            <li className="tarjeta" key={c.cliente}>
              <h2>{c.nombre}</h2>
              <p className="meta">{estadoDe(c, t)} · {c.alcance}</p>
              {c.ruta && <p className="fuente" style={{ overflowWrap: "anywhere" }}>{c.ruta}</p>}
              {c.motivo && <p>{c.motivo}</p>}
              {c.avisos.map((aviso, i) => <p className="alerta-datos" key={i}>{aviso}</p>)}
              {(c.diff || c.accion === "imprimir") && <button type="button" disabled={ocupado}
                aria-expanded={preview?.cliente === c.cliente}
                onClick={() => setPreview(preview?.cliente === c.cliente ? undefined : c)}>Vista previa de {c.nombre}</button>}
              {preview?.cliente === c.cliente && <section aria-label={`Vista previa de ${c.nombre}`}>
                <h3>{preview.diff ? "Diff exacto" : "Fragmento de configuración manual"}</h3>
                <pre style={{ overflowX: "auto" }} tabIndex={0}>{preview.diff || preview.fragmento}</pre>
                {puedeAplicar && sePuedeAplicar(preview) && (
                  <button type="button" disabled={ocupado} onClick={() => void aplicar()}>Aplicar cambios</button>
                )}
              </section>}
            </li>
          ))}
        </ul>
      ) : <p className="vacio">{t.conectarVacio}</p>)}
      {puedeRestaurar && <form onSubmit={restaurar}>
        <p><label>ID de la copia previa{" "}
          <input value={respaldo} disabled={ocupado} onChange={(e) => setRespaldo(e.target.value)}
            maxLength={128} required autoComplete="off" />
        </label>{" "}
        <button type="submit" disabled={ocupado || !respaldo.trim()}>Restaurar copia previa</button></p>
      </form>}
    </section>
  );
}
