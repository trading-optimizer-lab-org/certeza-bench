import { useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { crearCliente, type Cliente } from "./api/cliente";
import { crearTransporteHttp } from "./api/transporte-http";
import { ErrorApp, METODOS, type Metodo, type ModoPrivacidad, type Nota } from "./api/tipos";
import { termino, textos, type Idioma, type Modo, type Textos } from "./i18n";
import { Icono, Marca } from "./iconos";
import { Bandeja } from "./pantallas/Bandeja";
import { Conectar } from "./pantallas/Conectar";
import { Decisiones } from "./pantallas/Decisiones";
import { esNotaVisible, Notas } from "./pantallas/Notas";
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

interface ProyectoLocal {
  nombre: string;
  ruta: string;
}

const TEXTOS_EQUIPO = {
  es: {
    conectar: "Conectar a equipo", desconectar: "Desconectar", url: "URL del servidor",
    token: "Token Bearer", cancelar: "Cancelar", conectando: "Conectando…",
    error: "No se ha podido conectar. Comprueba la URL del servidor.",
    abrirCarpeta: "Abrir carpeta", errorCarpeta: "No se ha podido abrir esa carpeta.",
    proyecto: "Proyecto",
    claro: "Usar tema claro", oscuro: "Usar tema oscuro", buscar: "Buscar", ir: "Ir a", abrir: "Abrir", mover: "Navegar",
  },
  en: {
    conectar: "Connect to team", desconectar: "Disconnect", url: "Server URL",
    token: "Bearer token", cancelar: "Cancel", conectando: "Connecting…",
    error: "Could not connect. Check the server URL.",
    abrirCarpeta: "Open folder", errorCarpeta: "Could not open that folder.",
    proyecto: "Project",
    claro: "Use light theme", oscuro: "Use dark theme", buscar: "Search", ir: "Go to", abrir: "Open", mover: "Navigate",
  },
};

export function App({ cliente }: Props) {
  const [claro, setClaro] = useState(() => {
    try { return localStorage.getItem("certeza.tema") === "claro"; }
    catch { return false; }
  });
  useLayoutEffect(() => {
    document.documentElement.dataset.tema = claro ? "claro" : "oscuro";
  }, [claro]);

  function alternarTema() {
    setClaro(!claro);
    try { localStorage.setItem("certeza.tema", claro ? "oscuro" : "claro"); }
    catch { /* El tema sigue disponible durante la sesión. */ }
  }

  const [idioma, setIdioma] = useState<Idioma>("es");
  const [modo, setModo] = useState<Modo>("usuario");
  const [equipo, setEquipo] = useState<Conexion | null>(null);
  const [recarga, setRecarga] = useState(0);
  const [proyectos, setProyectos] = useState<ProyectoLocal[]>([]);
  const [proyectoActivo, setProyectoActivo] = useState("");
  const textosEquipo = TEXTOS_EQUIPO[idioma];

  useEffect(() => () => equipo?.abortar.abort(), [equipo]);

  useEffect(() => {
    if (cliente.transporte !== "tauri") return;
    const internos = window.__TAURI_INTERNALS__;
    if (!internos) return;
    let vivo = true;
    internos.invoke("listar_proyectos").then((res) => {
      if (!vivo || !res || typeof res !== "object") return;
      const datos = res as { activo?: unknown; proyectos?: unknown };
      const lista = Array.isArray(datos.proyectos)
        ? datos.proyectos.filter(
            (p): p is ProyectoLocal =>
              Boolean(p) && typeof p === "object" && typeof (p as ProyectoLocal).nombre === "string" && typeof (p as ProyectoLocal).ruta === "string"
          )
        : [];
      setProyectos(lista);
      setProyectoActivo(typeof datos.activo === "string" ? datos.activo : "");
    }).catch(() => { /* Si no hay registro, basta con Abrir carpeta. */ });
    return () => { vivo = false; };
  }, [cliente.transporte, recarga]);

  function desconectar() {
    equipo?.abortar.abort();
    setEquipo(null);
  }

  // Solo en la app de escritorio: el núcleo abre el diálogo nativo y cambia de memoria; la vista se recarga entera.
  async function abrirCarpeta() {
    const internos = window.__TAURI_INTERNALS__;
    if (!internos) throw new Error("sin app de escritorio");
    const elegida = await internos.invoke("seleccionar_carpeta");
    if (typeof elegida === "string") setRecarga((r) => r + 1);
  }

  async function cambiarProyecto(ruta: string) {
    const internos = window.__TAURI_INTERNALS__;
    if (!internos || !ruta) return;
    await internos.invoke("abrir_proyecto", { ruta });
    setProyectoActivo(ruta);
    setRecarga((r) => r + 1);
  }

  return (
    <VistaApp
      key={equipo ? "equipo" : `inicial-${recarga}`}
      cliente={equipo?.cliente ?? cliente}
      idioma={idioma}
      modo={modo}
      onIdioma={setIdioma}
      onModo={setModo}
      textosApp={textosEquipo}
      tema={
        <button type="button" className="fantasma icono-boton tema" onClick={alternarTema}
          aria-label={claro ? textosEquipo.oscuro : textosEquipo.claro} title={claro ? textosEquipo.oscuro : textosEquipo.claro}>
          <Icono nombre={claro ? "luna" : "sol"} tamano={17} />
        </button>
      }
      proyectos={proyectos}
      proyectoActivo={proyectoActivo}
      onCambiarProyecto={cliente.transporte === "tauri" ? cambiarProyecto : undefined}
      onAbrirCarpeta={cliente.transporte === "tauri" ? abrirCarpeta : undefined}
      controlEquipo={cliente.transporte === "falso" && (
        equipo
          ? <button type="button" onClick={desconectar}>{textosEquipo.desconectar}</button>
          : <PanelEquipo t={textosEquipo} onConectar={setEquipo} />
      )}
    />
  );
}

interface VistaProps extends Props {
  tema: ReactNode;
  idioma: Idioma;
  modo: Modo;
  onIdioma: (idioma: Idioma) => void;
  onModo: (modo: Modo) => void;
  controlEquipo: ReactNode;
  textosApp: typeof TEXTOS_EQUIPO.es;
  proyectos?: ProyectoLocal[];
  proyectoActivo?: string;
  onCambiarProyecto?: (ruta: string) => Promise<void>;
  onAbrirCarpeta?: () => Promise<void>;
}

function VistaApp({ cliente, idioma, modo, onIdioma, onModo, controlEquipo, textosApp, proyectos = [], proyectoActivo = "", onCambiarProyecto, onAbrirCarpeta, tema }: VistaProps) {
  const [pantalla, setPantalla] = useState<Pantalla>("notas");
  const [metodos, setMetodos] = useState<Metodo[] | null>(null);
  const [errorInicio, setErrorInicio] = useState(false);
  const [privacidad, setPrivacidad] = useState<ModoPrivacidad | null>(null);
  const [pendientes, setPendientes] = useState(0);
  const [buscando, setBuscando] = useState(false);
  const [destino, setDestino] = useState<Nota | null>(null);
  const [menuAbierto, setMenuAbierto] = useState(false);
  const botonMenu = useRef<HTMLButtonElement>(null);
  const focoAnterior = useRef<HTMLElement | null>(null);

  function buscar() {
    if (document.querySelector('[role="dialog"], dialog[open]')) return;
    focoAnterior.current = document.activeElement as HTMLElement | null;
    setBuscando(true);
  }

  function cerrarBusqueda() {
    setBuscando(false);
    requestAnimationFrame(() => focoAnterior.current?.focus({ preventScroll: true }));
  }

  function ir(id: Pantalla, nota?: Nota) {
    setMenuAbierto(false);
    setPantalla(id);
    setDestino(nota ?? null);
    setBuscando(false);
  }
  const [errorCarpeta, setErrorCarpeta] = useState(false);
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
        buscar();
      } else if (evento.key === "Escape") {
        if (buscando) cerrarBusqueda();
        else if (menuAbierto) {
          setMenuAbierto(false);
          botonMenu.current?.focus();
        }
      }
    }
    window.addEventListener("keydown", alPulsar);
    return () => window.removeEventListener("keydown", alPulsar);
  }, [buscando, menuAbierto]);

  function etiqueta(id: Pantalla): string {
    if (id === "notas" || id === "decisiones") return termino(idioma, modo, id);
    return t.pantallas[id];
  }

  const visibles = PANTALLAS.filter((o) => metodos?.includes(o.metodo));
  const activa = visibles.find((o) => o.id === pantalla)?.id ?? visibles[0]?.id;
  const propsPantalla = { cliente, t, modo: privacidad, metodos };

  async function pulsarCarpeta() {
    if (!onAbrirCarpeta) return;
    setErrorCarpeta(false);
    try {
      await onAbrirCarpeta();
    } catch {
      setErrorCarpeta(true);
    }
  }

  return (
    <div className="app" data-menu={menuAbierto}>
      <header className="barra-movil" inert={buscando}>
        <button ref={botonMenu} type="button" className="fantasma icono-boton" aria-label={t.navegacion}
          aria-controls="lateral" aria-expanded={menuAbierto} onClick={() => setMenuAbierto(!menuAbierto)}>
          <Icono nombre={menuAbierto ? "cerrar" : "lista"} tamano={20} />
        </button>
        <span className="marca"><Marca />certeza</span>
        <button type="button" className="fantasma icono-boton" aria-label={t.buscarTitulo} onClick={buscar}>
          <Icono nombre="buscar" tamano={18} />
        </button>
      </header>
      {menuAbierto && <div className="velo-menu" onClick={() => setMenuAbierto(false)} />}
      <aside className="barra" id="lateral" inert={buscando}>
        <div className="cabecera-barra">
          <p className="marca"><Marca />certeza</p>
          {tema}
        </div>
        {onCambiarProyecto && proyectos.length > 0 && (
          <div className="selector-proyecto">
            <Icono nombre="carpeta" tamano={15} />
            <select
              aria-label={textosApp.proyecto}
              value={proyectos.some((p) => p.ruta === proyectoActivo) ? proyectoActivo : ""}
              onChange={(e) => { if (e.target.value) void onCambiarProyecto(e.target.value).catch(() => setErrorCarpeta(true)); }}
            >
              {!proyectos.some((p) => p.ruta === proyectoActivo) && (
                <option value="" disabled>{proyectoActivo ? proyectoActivo.split(/[\\/]/).pop() : textosApp.proyecto}</option>
              )}
              {proyectos.map((p) => (
                <option key={p.ruta} value={p.ruta}>{p.nombre}</option>
              ))}
            </select>
            <Icono nombre="desplegar" tamano={13} />
          </div>
        )}
        <button type="button" className="atajo-buscar" aria-label={t.buscarTitulo} title={t.buscarTitulo}
          aria-keyshortcuts="Control+K" onClick={buscar}>
          <Icono nombre="buscar" tamano={16} />{textosApp.buscar}<kbd>Ctrl+K</kbd>
        </button>
        <nav aria-label={t.navegacion}>
          <ul className="menu">
            {visibles.map((o) => (
              <li key={o.id}>
                <button
                  type="button"
                  className="opcion"
                  aria-current={activa === o.id ? "page" : undefined}
                  onClick={() => ir(o.id)}
                >
                  <Icono nombre={o.id} tamano={18} />
                  <span className="opcion-texto">{etiqueta(o.id)}</span>
                  {o.id === "bandeja" && pendientes > 0 && (
                    <span className="contador">{pendientes}</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <div className="pie-barra">
          <p className={`privacidad modo-${privacidad ?? "desconocido"}`}
            title={privacidad ? t.modosExplicacion[privacidad] : undefined}>
            <Icono nombre="privacidad" tamano={15} />
            {privacidad ? t.modosPrivacidad[privacidad] : t.privacidadDesconocida}
          </p>
          {cliente.transporte === "falso" && <p className="demostracion" role="status">{t.demostracion}</p>}
          {controlEquipo}
          {onAbrirCarpeta && (
            <button type="button" className="fantasma" onClick={() => void pulsarCarpeta()}>
              <Icono nombre="carpeta" />
              {textosApp.abrirCarpeta}
            </button>
          )}
          {errorCarpeta && <p className="aviso" role="alert">{textosApp.errorCarpeta}</p>}
          <div className="controles">
            <div className="campo-compacto">
              <Icono nombre="idioma" />
              <label htmlFor={idIdioma}>{t.idiomaEtiqueta}</label>
              <select id={idIdioma} value={idioma} onChange={(e) => onIdioma(e.target.value === "en" ? "en" : "es")}>
                <option value="es">ES</option>
                <option value="en">EN</option>
              </select>
              <Icono nombre="desplegar" tamano={13} />
            </div>
            <div className="campo-compacto">
              <Icono nombre="vocabulario" />
              <label htmlFor={idVocabulario}>{t.vocabularioEtiqueta}</label>
              <select id={idVocabulario} value={modo} onChange={(e) => onModo(e.target.value === "tecnico" ? "tecnico" : "usuario")}>
                <option value="usuario">{t.vocabularioUsuario}</option>
                <option value="tecnico">{t.vocabularioTecnico}</option>
              </select>
              <Icono nombre="desplegar" tamano={13} />
            </div>
          </div>
        </div>
      </aside>
      <main key={activa} className={activa === "notas" ? "contenido contenido-notas" : "contenido"} inert={buscando}>
        {activa === "notas" ? (
          <>
            <h1 className="oculto">{etiqueta("notas")}</h1>
            <Notas cliente={cliente} t={t} abrirPrimera destino={destino} />
          </>
        ) : (
          <div className={`pagina pagina-${activa}`}>
            {activa && <h1>{etiqueta(activa)}</h1>}
            {!activa && <p className="aviso" role={errorInicio ? "alert" : "status"}>
              {errorInicio ? t.errorCarga : metodos ? "El motor no anuncia pantallas disponibles." : t.cargando}
            </p>}
            {activa === "bandeja" && <Bandeja cliente={cliente} t={t} onPendientes={setPendientes} />}
            {activa === "preguntas" && <Preguntas {...propsPantalla} />}
            {activa === "decisiones" && <Decisiones {...propsPantalla} />}
            {activa === "privacidad" && <Privacidad {...propsPantalla} onModo={setPrivacidad} />}
            {activa === "conectar" && <Conectar {...propsPantalla} />}
          </div>
        )}
      </main>
      {buscando && (
        <BuscadorRapido
          cliente={cliente}
          t={t}
          opciones={visibles.map((o) => ({ id: o.id, texto: etiqueta(o.id) }))}
          textosApp={textosApp}
          onElegir={ir}
          onCerrar={cerrarBusqueda}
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

  if (!abierto) return <button type="button" onClick={() => setAbierto(true)}><Icono nombre="conectar" />{t.conectar}</button>;

  return (
    <form className="formulario-equipo" onSubmit={conectar} autoComplete="off">
      <label htmlFor={idUrl}>{t.url}</label>
      <input id={idUrl} type="url" required autoFocus value={url} onChange={(e) => setUrl(e.target.value)} />
      <label htmlFor={idToken}>{t.token}</label>
      <input id={idToken} type="password" required autoComplete="off" value={token}
        onChange={(e) => setToken(e.target.value)} />
      <div className="acciones">
        <button type="submit" className="primario" disabled={conectando}>{conectando ? t.conectando : t.conectar}</button>
        <button type="button" onClick={cancelar}>{t.cancelar}</button>
      </div>
      {error && <p className="aviso" role="alert">{error}</p>}
    </form>
  );
}

interface BuscadorProps {
  cliente: Cliente;
  t: Textos;
  opciones: { id: Pantalla; texto: string }[];
  textosApp: typeof TEXTOS_EQUIPO.es;
  onElegir: (id: Pantalla, nota?: Nota) => void;
  onCerrar: () => void;
}

function BuscadorRapido({ cliente, t, opciones, textosApp, onElegir, onCerrar }: BuscadorProps) {
  const [consulta, setConsulta] = useState("");
  const [notas, setNotas] = useState<Nota[]>([]);
  const [indice, setIndice] = useState(0);
  const lista = useId();
  const hayNotas = opciones.some((o) => o.id === "notas");

  useEffect(() => {
    if (!hayNotas) return;
    let vivo = true;
    cliente.notas.listar()
      .then((datos) => { if (vivo) setNotas(datos.filter(esNotaVisible)); })
      .catch(() => undefined);
    return () => { vivo = false; };
  }, [cliente, hayNotas]);

  const buscado = consulta.trim().toLowerCase();
  const entradas = [
    ...opciones.filter((o) => o.texto.toLowerCase().includes(buscado)).map((o) => ({ ...o, nota: undefined })),
    ...notas.filter((n) => [n.titulo, n.ruta].some((v) => v.toLowerCase().includes(buscado)))
      .map((nota) => ({ id: "notas" as const, texto: nota.titulo, nota })),
  ];
  const actual = entradas[indice];
  useEffect(() => {
    document.getElementById(`${lista}-${indice}`)?.scrollIntoView?.({ block: "nearest" });
  }, [indice, lista, consulta]);

  return (
    <div className="superposicion" onMouseDown={(e) => { if (e.target === e.currentTarget) onCerrar(); }}>
      <div role="dialog" aria-modal="true" aria-label={t.buscarTitulo} className="buscador paleta"
        onKeyDown={(e) => {
          if (e.key === "Tab") {
            e.preventDefault();
            const selector = e.target instanceof HTMLInputElement ? ".cerrar" : "input";
            e.currentTarget.querySelector<HTMLElement>(selector)?.focus();
          }
        }}>
        <form onSubmit={(e) => {
          e.preventDefault();
          if (actual) onElegir(actual.id, actual.nota);
        }}>
          <Icono nombre="buscar" tamano={21} />
          <input
            autoFocus
            type="search"
            role="combobox"
            aria-expanded="true"
            aria-autocomplete="list"
            aria-controls={lista}
            aria-activedescendant={actual ? `${lista}-${indice}` : undefined}
            value={consulta}
            onChange={(e) => { setConsulta(e.target.value); setIndice(0); }}
            onKeyDown={(e) => {
              if (!entradas.length || !["ArrowDown", "ArrowUp"].includes(e.key)) return;
              e.preventDefault();
              const salto = e.key === "ArrowDown" ? 1 : -1;
              setIndice((i) => (i + salto + entradas.length) % entradas.length);
            }}
            placeholder={t.buscarMarcador}
            aria-label={t.buscarTitulo}
          />
          <button type="button" className="cerrar fantasma" aria-label={t.cerrar} onClick={onCerrar}><kbd>Esc</kbd></button>
        </form>
        <ul id={lista} role="listbox" aria-label={t.buscarMarcador}>
          {entradas.map(({ id, texto, nota }, i) => (
            <li key={nota?.ruta ?? id} id={`${lista}-${i}`} role="option" aria-selected={i === indice}
              onMouseDown={(e) => e.preventDefault()} onMouseMove={() => setIndice(i)} onClick={() => onElegir(id, nota)}>
              <Icono nombre={nota ? "documento" : id} tamano={17} />
              <span>{texto}</span><small>{nota?.ruta ?? textosApp.ir}</small>
            </li>
          ))}
        </ul>
        {!entradas.length && <p role="status">{t.buscarSinResultados}</p>}
        <div className="pie-buscador">
          <span><kbd>↑</kbd> <kbd>↓</kbd> {textosApp.mover}</span>
          <span><kbd>↵</kbd> {textosApp.abrir}</span>
        </div>
      </div>
    </div>
  );
}
