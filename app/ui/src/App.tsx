import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { crearCliente, type Cliente } from "./api/cliente";
import { crearTransporteHttp } from "./api/transporte-http";
import { ErrorApp, METODOS, type Metodo, type ModoPrivacidad, type Nota } from "./api/tipos";
import { termino, textos, type Idioma, type Modo, type Textos } from "./i18n";
import { Bandeja } from "./pantallas/Bandeja";
import { Conectar } from "./pantallas/Conectar";
import { Decisiones } from "./pantallas/Decisiones";
import { Notas } from "./pantallas/Notas";
import { Preguntas } from "./pantallas/Preguntas";
import { Privacidad } from "./pantallas/Privacidad";

type Pantalla = "notas" | "bandeja" | "preguntas" | "decisiones" | "privacidad" | "conectar";

const PANTALLAS: readonly { id: Pantalla; metodo: Metodo }[] = [
  { id: "notas", metodo: "notas.listar" },
  { id: "bandeja", metodo: "bandeja.listar" },
  { id: "preguntas", metodo: "buscar.ask" },
  { id: "decisiones", metodo: "decisiones.listar" },
  { id: "privacidad", metodo: "privacidad.estado" },
  { id: "conectar", metodo: "conectar.detectar" },
];

interface Props {
  cliente: Cliente;
}

interface Conexion {
  cliente: Cliente;
  abortar: AbortController;
}

const TEXTOS_EQUIPO = {
  es: {
    conectar: "Conectar a equipo", desconectar: "Desconectar", url: "URL del servidor",
    token: "Token Bearer", cancelar: "Cancelar", conectando: "Conectando…",
    error: "No se ha podido conectar. Comprueba la URL del servidor.",
  },
  en: {
    conectar: "Connect to team", desconectar: "Disconnect", url: "Server URL",
    token: "Bearer token", cancelar: "Cancel", conectando: "Connecting…",
    error: "Could not connect. Check the server URL.",
  },
};

export function App({ cliente }: Props) {
  const [idioma, setIdioma] = useState<Idioma>("es");
  const [modo, setModo] = useState<Modo>("usuario");
  const [equipo, setEquipo] = useState<Conexion | null>(null);
  const textosEquipo = TEXTOS_EQUIPO[idioma];

  useEffect(() => () => equipo?.abortar.abort(), [equipo]);

  function desconectar() {
    equipo?.abortar.abort();
    setEquipo(null);
  }

  return (
    <VistaApp
      key={equipo ? "equipo" : "inicial"}
      cliente={equipo?.cliente ?? cliente}
      idioma={idioma}
      modo={modo}
      onIdioma={setIdioma}
      onModo={setModo}
      controlEquipo={cliente.transporte === "falso" && (
        equipo
          ? <button type="button" onClick={desconectar}>{textosEquipo.desconectar}</button>
          : <PanelEquipo t={textosEquipo} onConectar={setEquipo} />
      )}
    />
  );
}

interface VistaProps extends Props {
  idioma: Idioma;
  modo: Modo;
  onIdioma: (idioma: Idioma) => void;
  onModo: (modo: Modo) => void;
  controlEquipo: ReactNode;
}

function VistaApp({ cliente, idioma, modo, onIdioma, onModo, controlEquipo }: VistaProps) {
  const [pantalla, setPantalla] = useState<Pantalla>("notas");
  const [metodos, setMetodos] = useState<Metodo[] | null>(null);
  const [errorInicio, setErrorInicio] = useState(false);
  const [privacidad, setPrivacidad] = useState<ModoPrivacidad | null>(null);
  const [pendientes, setPendientes] = useState(0);
  const [buscando, setBuscando] = useState(false);
  const idIdioma = useId();
  const idVocabulario = useId();
  const t: Textos = textos(idioma);

  useEffect(() => {
    document.documentElement.lang = idioma;
  }, [idioma]);

  useEffect(() => {
    let vivo = true;
    setMetodos(null);
    setPrivacidad(null);
    setPendientes(0);
    setErrorInicio(false);
    cliente
      .info()
      .then((info) => {
        if (!vivo) return;
        const disponibles = METODOS.filter((m) => info.metodos_disponibles.includes(m));
        setMetodos(disponibles);
        setPrivacidad(info.privacidad.modo);
        if (disponibles.includes("bandeja.listar")) {
          cliente.rpc("bandeja.listar")
            .then(({ decisiones, notas }) => {
              if (vivo) setPendientes(decisiones.length + notas.length);
            })
            .catch(() => undefined);
        }
      })
      .catch(() => {
        if (vivo) setErrorInicio(true);
      });
    return () => {
      vivo = false;
    };
  }, [cliente]);

  useEffect(() => {
    function alPulsar(evento: KeyboardEvent) {
      if ((evento.ctrlKey || evento.metaKey) && evento.key.toLowerCase() === "k") {
        evento.preventDefault();
        setBuscando(true);
      } else if (evento.key === "Escape") {
        setBuscando(false);
      }
    }
    window.addEventListener("keydown", alPulsar);
    return () => window.removeEventListener("keydown", alPulsar);
  }, []);

  function etiqueta(id: Pantalla): string {
    if (id === "notas" || id === "decisiones") return termino(idioma, modo, id);
    return t.pantallas[id];
  }

  const visibles = PANTALLAS.filter((o) => metodos?.includes(o.metodo));
  const activa = visibles.find((o) => o.id === pantalla)?.id ?? visibles[0]?.id;
  const propsPantalla = { cliente, t, modo: privacidad, metodos };

  return (
    <div className="app">
      <aside className="barra">
        <p className="marca">certeza</p>
        {cliente.transporte === "falso" && (
          <p className="demostracion" role="status">
            {t.demostracion}
          </p>
        )}
        {controlEquipo}
        <nav aria-label={t.navegacion}>
          <ul className="menu">
            {visibles.map((o) => (
              <li key={o.id}>
                <button
                  type="button"
                  className="opcion"
                  aria-current={activa === o.id ? "page" : undefined}
                  onClick={() => setPantalla(o.id)}
                >
                  <span>{etiqueta(o.id)}</span>
                  {o.id === "bandeja" && pendientes > 0 && (
                    <span className="contador">{pendientes}</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <div className="controles">
          <label htmlFor={idIdioma}>{t.idiomaEtiqueta}</label>
          <select id={idIdioma} value={idioma} onChange={(e) => onIdioma(e.target.value === "en" ? "en" : "es")}>
            <option value="es">ES</option>
            <option value="en">EN</option>
          </select>
          <label htmlFor={idVocabulario}>{t.vocabularioEtiqueta}</label>
          <select id={idVocabulario} value={modo} onChange={(e) => onModo(e.target.value === "tecnico" ? "tecnico" : "usuario")}>
            <option value="usuario">{t.vocabularioUsuario}</option>
            <option value="tecnico">{t.vocabularioTecnico}</option>
          </select>
        </div>
        <p className={`privacidad modo-${privacidad ?? "desconocido"}`}>
          {privacidad ? t.modosPrivacidad[privacidad] : t.privacidadDesconocida}
        </p>
      </aside>
      <main className="contenido">
        {activa && <h1>{etiqueta(activa)}</h1>}
        {!activa && <p className="aviso" role={errorInicio ? "alert" : "status"}>
          {errorInicio ? t.errorCarga : metodos ? "El motor no anuncia pantallas disponibles." : t.cargando}
        </p>}
        {activa === "notas" && <Notas cliente={cliente} t={t} />}
        {activa === "bandeja" && <Bandeja cliente={cliente} t={t} />}
        {activa === "preguntas" && <Preguntas {...propsPantalla} />}
        {activa === "decisiones" && <Decisiones {...propsPantalla} />}
        {activa === "privacidad" && <Privacidad {...propsPantalla} onModo={setPrivacidad} />}
        {activa === "conectar" && <Conectar {...propsPantalla} />}
      </main>
      {buscando && (
        <BuscadorRapido
          cliente={cliente}
          t={t}
          opciones={visibles.map((o) => ({ id: o.id, texto: etiqueta(o.id) }))}
          onElegir={(id) => {
            setPantalla(id);
            setBuscando(false);
          }}
          onCerrar={() => setBuscando(false)}
        />
      )}
    </div>
  );
}

interface PanelEquipoProps {
  t: typeof TEXTOS_EQUIPO.es;
  onConectar: (conexion: Conexion) => void;
}

function PanelEquipo({ t, onConectar }: PanelEquipoProps) {
  const [abierto, setAbierto] = useState(false);
  const [url, setUrl] = useState(() => window.location.origin);
  const [token, setToken] = useState("");
  const [conectando, setConectando] = useState(false);
  const [error, setError] = useState("");
  const intento = useRef<AbortController | null>(null);
  const idUrl = useId();
  const idToken = useId();

  useEffect(() => () => intento.current?.abort(), []);

  async function conectar(evento: FormEvent<HTMLFormElement>) {
    evento.preventDefault();
    if (intento.current || !token.trim()) return;
    const abortar = new AbortController();
    intento.current = abortar;
    setToken("");
    setError("");
    setConectando(true);
    try {
      const cliente = crearCliente(crearTransporteHttp({ base: url, token: token.trim(), signal: abortar.signal }));
      // /salud es público. La conexión necesita una operación autenticada.
      await cliente.notas.listar();
      if (abortar.signal.aborted) return;
      intento.current = null;
      onConectar({ cliente, abortar });
    } catch (causa) {
      if (abortar.signal.aborted) return;
      abortar.abort();
      intento.current = null;
      setConectando(false);
      setError(causa instanceof ErrorApp ? causa.message : t.error);
    }
  }

  function cancelar() {
    intento.current?.abort();
    intento.current = null;
    setToken("");
    setError("");
    setConectando(false);
    setAbierto(false);
  }

  if (!abierto) return <button type="button" onClick={() => setAbierto(true)}>{t.conectar}</button>;

  return (
    <form className="controles" onSubmit={conectar} autoComplete="off">
      <label htmlFor={idUrl}>{t.url}</label>
      <input id={idUrl} type="url" required autoFocus value={url} onChange={(e) => setUrl(e.target.value)} />
      <label htmlFor={idToken}>{t.token}</label>
      <input id={idToken} type="password" required autoComplete="off" value={token}
        onChange={(e) => setToken(e.target.value)} />
      <button type="submit" disabled={conectando}>{conectando ? t.conectando : t.conectar}</button>
      <button type="button" onClick={cancelar}>{t.cancelar}</button>
      {error && <p className="aviso" role="alert">{error}</p>}
    </form>
  );
}

interface BuscadorProps {
  cliente: Cliente;
  t: Textos;
  opciones: { id: Pantalla; texto: string }[];
  onElegir: (id: Pantalla) => void;
  onCerrar: () => void;
}

function BuscadorRapido({ cliente, t, opciones, onElegir, onCerrar }: BuscadorProps) {
  const [consulta, setConsulta] = useState("");
  const [notas, setNotas] = useState<Nota[]>([]);
  const hayNotas = opciones.some((o) => o.id === "notas");

  useEffect(() => {
    if (!hayNotas) return;
    let vivo = true;
    cliente.notas
      .listar()
      .then((lista) => { if (vivo) setNotas(lista); })
      .catch(() => undefined);
    return () => { vivo = false; };
  }, [cliente, hayNotas]);

  const buscado = consulta.trim().toLowerCase();
  const pantallas = opciones.filter((o) => o.texto.toLowerCase().includes(buscado));
  const coincidencias = hayNotas ? notas.filter((n) => n.titulo.toLowerCase().includes(buscado)) : [];

  function alEnviar(evento: FormEvent<HTMLFormElement>) {
    evento.preventDefault();
    const primera = pantallas[0];
    if (primera) onElegir(primera.id);
    else if (coincidencias.length > 0) onElegir("notas");
  }

  return (
    <div className="superposicion">
      <div role="dialog" aria-modal="true" aria-label={t.buscarTitulo} className="buscador">
        <form onSubmit={alEnviar}>
          <input
            autoFocus
            type="search"
            value={consulta}
            onChange={(e) => setConsulta(e.target.value)}
            placeholder={t.buscarMarcador}
            aria-label={t.buscarTitulo}
          />
        </form>
        <ul>
          {pantallas.map((o) => (
            <li key={o.id}>
              <button type="button" onClick={() => onElegir(o.id)}>
                {o.texto}
              </button>
            </li>
          ))}
          {coincidencias.map((n) => (
            <li key={n.ruta}>
              <button type="button" onClick={() => onElegir("notas")}>
                {n.titulo}
              </button>
            </li>
          ))}
        </ul>
        {pantallas.length + coincidencias.length === 0 && <p>{t.buscarSinResultados}</p>}
        <button type="button" className="cerrar" onClick={onCerrar}>
          {t.cerrar}
        </button>
      </div>
    </div>
  );
}
