//! Ordenes que la interfaz puede pedir al nucleo. Todo pasa por una lista cerrada antes de llegar a Python.

use crate::sidecar::{
    Config, ErrorRpc, Sidecar, COD_LOCAL, COD_METODO_NO_PERMITIDO, COD_PARAMETROS,
};
use crate::vigilante::Vigilante;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_dialog::DialogExt;

/// Lista cerrada de metodos del motor. Debe coincidir con `app/contrato/app-rpc.schema.json`
/// (lo comprueba el test `lista_igual_que_contrato`).
pub const METODOS_PERMITIDOS: &[&str] = &[
    "sistema.info",
    "sistema.ping",
    "notas.listar",
    "notas.leer",
    "notas.escribir",
    "notas.crear",
    "buscar.ask",
    "buscar.search",
    "buscar.expand",
    "decisiones.listar",
    "decisiones.decidir",
    "decisiones.sustituir",
    "bandeja.listar",
    "bandeja.aprobar",
    "bandeja.rechazar",
    "ingesta.analizar",
    "ingesta.preparar",
    "ingesta.aplicar",
    "ingesta.deshacer",
    "privacidad.estado",
    "privacidad.fijar",
    "accesos.listar",
    "informe.aepd",
    "conectar.detectar",
    "conectar.aplicar",
    "conectar.restaurar",
    "salud.resumen",
    "examen.ejecutar",
    "cliente.borrar",
];

pub const EVENTO_CAMBIO: &str = "memoria-cambio";
const MAX_URL: usize = 2048;

pub fn metodo_permitido(metodo: &str) -> bool {
    METODOS_PERMITIDOS.contains(&metodo)
}

/// Los parametros son siempre un objeto; `null` o ausentes equivalen a `{}`.
pub fn validar_parametros(parametros: Option<Value>) -> Result<Value, ErrorRpc> {
    match parametros {
        None | Some(Value::Null) => Ok(json!({})),
        Some(v @ Value::Object(_)) => Ok(v),
        Some(_) => Err(ErrorRpc::nuevo(
            COD_PARAMETROS,
            "los parametros deben ser un objeto",
        )),
    }
}

/// Solo `http` y `https` con servidor y sin usuario ni clave. Devuelve la URL normalizada,
/// que es la que se abre, nunca el texto original.
pub fn validar_url_externa(url: &str) -> Result<tauri::Url, ErrorRpc> {
    let rechazo = || ErrorRpc::nuevo(COD_PARAMETROS, "solo se abren enlaces http o https");
    if url.len() > MAX_URL || url.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return Err(rechazo());
    }
    let minus = url.to_ascii_lowercase();
    if !(minus.starts_with("http://") || minus.starts_with("https://")) {
        return Err(rechazo());
    }
    let u = tauri::Url::parse(url).map_err(|_| rechazo())?;
    let host_ok = u.host_str().is_some_and(|h| !h.is_empty());
    if !matches!(u.scheme(), "http" | "https")
        || !host_ok
        || !u.username().is_empty()
        || u.password().is_some()
    {
        return Err(rechazo());
    }
    Ok(u)
}

/// Estado compartido del nucleo: el motor Python y el vigilante de la carpeta abierta.
pub struct Nucleo {
    sidecar: OnceLock<Sidecar>,
    vigilante: Mutex<Option<Vigilante>>,
    carpeta_actual: Mutex<Option<PathBuf>>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct ProyectoRegistrado {
    nombre: String,
    ruta: PathBuf,
}

fn archivo_proyectos() -> Option<PathBuf> {
    let base = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)?;
    Some(base.join(".certeza").join("proyectos.json"))
}

fn leer_proyectos_desde(archivo: &Path) -> Vec<ProyectoRegistrado> {
    let Ok(texto) = std::fs::read_to_string(archivo) else {
        return Vec::new();
    };
    let Ok(Value::Array(items)) = serde_json::from_str::<Value>(&texto) else {
        return Vec::new();
    };
    let mut salida = Vec::new();
    for item in items {
        let Some(ruta_txt) = item.get("ruta").and_then(Value::as_str) else {
            continue;
        };
        let ruta = PathBuf::from(ruta_txt);
        if !ruta.is_dir() {
            continue;
        }
        let nombre = item
            .get("nombre")
            .and_then(Value::as_str)
            .filter(|s| !s.trim().is_empty())
            .map(str::to_string)
            .or_else(|| ruta.file_name().map(|n| n.to_string_lossy().into_owned()))
            .unwrap_or_else(|| ruta_txt.to_string());
        salida.push(ProyectoRegistrado { nombre, ruta });
    }
    salida.sort_by(|a, b| a.nombre.to_lowercase().cmp(&b.nombre.to_lowercase()));
    salida
}

fn buscar_proyecto_registrado(archivo: &Path, ruta: &str) -> Result<PathBuf, ErrorRpc> {
    let objetivo = std::fs::canonicalize(ruta)
        .map_err(|_| ErrorRpc::nuevo(COD_PARAMETROS, "proyecto no valido"))?;
    for proyecto in leer_proyectos_desde(archivo) {
        if let Ok(canon) = std::fs::canonicalize(&proyecto.ruta) {
            if canon == objetivo {
                return Ok(proyecto.ruta);
            }
        }
    }
    Err(ErrorRpc::nuevo(COD_PARAMETROS, "proyecto no registrado"))
}

fn carpeta_inicial(carpeta: Option<&Path>) -> Option<PathBuf> {
    if let Some(c) = carpeta {
        return Some(c.to_path_buf());
    }
    if let Ok(env_dir) = std::env::var("CERTEZA_CARPETA") {
        if !env_dir.trim().is_empty() {
            return Some(PathBuf::from(env_dir));
        }
    }
    std::env::current_dir().ok()
}

fn config_python(app: &AppHandle, carpeta: Option<&Path>) -> Config {
    let inicial = carpeta_inicial(carpeta);
    let mut config = Config::python(inicial.as_deref());
    let ejecutable = if cfg!(windows) {
        "python/python.exe"
    } else {
        "python/bin/python3"
    };
    if let Ok(recursos) = app.path().resource_dir() {
        let python = recursos.join(ejecutable);
        if python.is_file() {
            config.programa = python.to_string_lossy().into_owned();
        }
    }
    config
}

fn rutas_del_aviso(mut rutas: Vec<String>) -> Vec<String> {
    // El motor renombra estos temporales sobre la nota durante la escritura atómica.
    rutas.retain(|ruta| !ruta.ends_with(".certeza-tmp"));
    rutas
}

impl Nucleo {
    pub fn nuevo() -> Self {
        Nucleo {
            sidecar: OnceLock::new(),
            vigilante: Mutex::new(None),
            carpeta_actual: Mutex::new(carpeta_inicial(None)),
        }
    }

    /// Abre una carpeta de memoria: relanza el motor con `--carpeta` y vigila sus cambios.
    pub fn abrir_carpeta(&self, app: &AppHandle, carpeta: PathBuf) -> Result<(), ErrorRpc> {
        let mut activo = self.vigilante.lock().unwrap_or_else(|e| e.into_inner());
        let destino_aviso = app.clone();
        let vigilante = Vigilante::iniciar(&carpeta, false, move |rutas| {
            let rutas = rutas_del_aviso(rutas);
            if !rutas.is_empty() {
                let _ = destino_aviso.emit(EVENTO_CAMBIO, json!({ "rutas": rutas }));
            }
        })
        .map_err(|e| ErrorRpc::nuevo(COD_LOCAL, format!("no se puede vigilar la carpeta: {e}")))?;
        let config = config_python(app, Some(&carpeta));
        if let Some(sidecar) = self.sidecar.get() {
            sidecar.reconfigurar(config);
        } else {
            self.sidecar.get_or_init(|| Sidecar::nuevo(config));
        }
        *activo = Some(vigilante);
        let mut actual = self.carpeta_actual.lock().unwrap_or_else(|e| e.into_inner());
        *actual = Some(carpeta);
        Ok(())
    }

    fn llamar(
        &self,
        metodo: &str,
        parametros: Value,
        config: impl FnOnce() -> Config,
    ) -> Result<Value, ErrorRpc> {
        // Evita asociar la huella al vigilante de otra carpeta al cambiar de proyecto.
        let vigilante = self.vigilante.lock().unwrap_or_else(|e| e.into_inner());
        let resultado = self
            .sidecar
            .get_or_init(|| Sidecar::nuevo(config()))
            .llamar(metodo, parametros)?;
        let huella = resultado
            .get("etag")
            .and_then(Value::as_str)
            .or_else(|| resultado.get("sha256").and_then(Value::as_str));
        if let ("notas.escribir", Some(vigilante), Some(ruta), Some(huella)) = (
            metodo,
            vigilante.as_ref(),
            resultado.get("ruta").and_then(Value::as_str),
            huella,
        ) {
            // El RPC devuelve rutas relativas a memoria/ y el vigilante usa la raíz del proyecto.
            vigilante.registrar_propia(
                &format!("memoria/{ruta}"),
                huella.strip_prefix("sha256:").unwrap_or(huella),
            );
        }
        Ok(resultado)
    }

    pub fn detener(&self) {
        let mut vigilante = self.vigilante.lock().unwrap_or_else(|e| e.into_inner());
        vigilante.take();
        if let Some(sidecar) = self.sidecar.get() {
            sidecar.detener();
        }
    }
}

#[tauri::command]
pub async fn rpc(
    app: AppHandle,
    estado: State<'_, Arc<Nucleo>>,
    metodo: String,
    parametros: Option<Value>,
) -> Result<Value, ErrorRpc> {
    if !metodo_permitido(&metodo) {
        return Err(ErrorRpc::nuevo(
            COD_METODO_NO_PERMITIDO,
            "metodo no permitido",
        ));
    }
    let parametros = validar_parametros(parametros)?;
    let nucleo = estado.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        nucleo.llamar(&metodo, parametros, || config_python(&app, None))
    })
    .await
    .map_err(|e| ErrorRpc::nuevo(COD_LOCAL, format!("fallo interno: {e}")))?
}

#[tauri::command]
pub fn abrir_enlace_externo(url: String) -> Result<(), ErrorRpc> {
    let url = validar_url_externa(&url)?;
    tauri_plugin_opener::open_url(url.as_str(), None::<&str>)
        .map_err(|e| ErrorRpc::nuevo(COD_LOCAL, format!("no se pudo abrir el enlace: {e}")))
}

#[tauri::command]
pub async fn seleccionar_carpeta(
    app: AppHandle,
    estado: State<'_, Arc<Nucleo>>,
) -> Result<Option<String>, ErrorRpc> {
    let nucleo = estado.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let Some(elegida) = app.dialog().file().blocking_pick_folder() else {
            return Ok(None);
        };
        let carpeta = elegida
            .into_path()
            .map_err(|e| ErrorRpc::nuevo(COD_LOCAL, format!("carpeta no valida: {e}")))?;
        nucleo.abrir_carpeta(&app, carpeta.clone())?;
        Ok(Some(carpeta.to_string_lossy().into_owned()))
    })
    .await
    .map_err(|e| ErrorRpc::nuevo(COD_LOCAL, format!("fallo interno: {e}")))?
}

#[tauri::command]
pub fn listar_proyectos(estado: State<'_, Arc<Nucleo>>) -> Value {
    let proyectos = archivo_proyectos()
        .map(|p| leer_proyectos_desde(&p))
        .unwrap_or_default();
    let activo_path = estado
        .carpeta_actual
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let activo_canon = activo_path
        .as_deref()
        .and_then(|p| std::fs::canonicalize(p).ok());
    let mut activo = activo_path.map(|p| p.to_string_lossy().into_owned());
    let lista: Vec<Value> = proyectos
        .into_iter()
        .map(|p| {
            let ruta_str = p.ruta.to_string_lossy().into_owned();
            if let (Some(ac), Ok(pc)) = (&activo_canon, std::fs::canonicalize(&p.ruta)) {
                if ac == &pc {
                    activo = Some(ruta_str.clone());
                }
            }
            json!({ "nombre": p.nombre, "ruta": ruta_str })
        })
        .collect();
    json!({ "activo": activo, "proyectos": lista })
}

#[tauri::command]
pub async fn abrir_proyecto(
    app: AppHandle,
    estado: State<'_, Arc<Nucleo>>,
    ruta: String,
) -> Result<String, ErrorRpc> {
    let nucleo = estado.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let archivo = archivo_proyectos()
            .ok_or_else(|| ErrorRpc::nuevo(COD_LOCAL, "no se encontro el registro de proyectos"))?;
        let carpeta = buscar_proyecto_registrado(&archivo, &ruta)?;
        nucleo.abrir_carpeta(&app, carpeta.clone())?;
        Ok(carpeta.to_string_lossy().into_owned())
    })
    .await
    .map_err(|e| ErrorRpc::nuevo(COD_LOCAL, format!("fallo interno: {e}")))?
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;
    use std::fs;
    use std::sync::mpsc;
    use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

    #[test]
    fn escribir_por_rpc_solo_avisa_de_cambios_externos() {
        struct ProyectoTemporal(PathBuf);
        impl Drop for ProyectoTemporal {
            fn drop(&mut self) {
                let _ = fs::remove_dir_all(&self.0);
            }
        }

        let identificador = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let proyecto = ProyectoTemporal(std::env::temp_dir().join(format!(
            "certeza-rpc-{}-{identificador}",
            std::process::id()
        )));
        let notas = proyecto.0.join("memoria/notas");
        fs::create_dir_all(&notas).unwrap();
        let (tx, rx) = mpsc::channel();
        let vigilante = Vigilante::iniciar(&proyecto.0, false, move |rutas| {
            let _ = tx.send(rutas_del_aviso(rutas));
        })
        .unwrap();
        let motor = r#"
import hashlib, json, sys
from pathlib import Path

for linea in sys.stdin:
    peticion = json.loads(linea)
    ruta = peticion["params"]["ruta"]
    nota = Path(sys.argv[1]) / "memoria" / ruta
    temporal = nota.with_suffix(".certeza-tmp")
    datos = b"escritura del proceso Python"
    temporal.write_bytes(datos)
    temporal.replace(nota)
    huella = hashlib.sha256(datos).hexdigest()
    resultado = {"ruta": ruta}
    if nota.stem == "etag":
        resultado["etag"] = "sha256:" + huella
    else:
        resultado["sha256"] = huella
    print(json.dumps({"jsonrpc": "2.0", "id": peticion["id"], "result": resultado}), flush=True)
"#;
        let nucleo = Nucleo {
            sidecar: OnceLock::new(),
            vigilante: Mutex::new(Some(vigilante)),
            carpeta_actual: Mutex::new(Some(proyecto.0.clone())),
        };
        for ruta in ["notas/etag.md", "notas/sha.md"] {
            let resultado = nucleo.llamar("notas.escribir", json!({"ruta": ruta}), || {
                let mut config = Config::python(None);
                config.args = vec![
                    "-I".into(),
                    "-c".into(),
                    motor.into(),
                    proyecto.0.to_string_lossy().into_owned(),
                ];
                config
            });
            assert_eq!(resultado.unwrap()["ruta"], ruta);
        }
        fs::write(notas.join("externa.md"), "escritura externa").unwrap();

        let limite = Instant::now() + Duration::from_secs(8);
        loop {
            let rutas = rx
                .recv_timeout(limite.saturating_duration_since(Instant::now()))
                .unwrap();
            assert!(
                !rutas.iter().any(|ruta| {
                    ruta == "memoria/notas/etag.md" || ruta == "memoria/notas/sha.md"
                }),
                "{rutas:?}"
            );
            if rutas.iter().any(|ruta| ruta == "memoria/notas/externa.md") {
                break;
            }
        }
    }

    #[test]
    fn solo_pasan_metodos_de_la_lista() {
        assert!(metodo_permitido("sistema.info"));
        for malo in [
            "",
            "sistema",
            "sistema.info ",
            "SISTEMA.INFO",
            "sistema.info\n",
            "__proto__",
            "orden.rechazada",
            "notas.borrar_todo",
            "../sistema.info",
        ] {
            assert!(!metodo_permitido(malo), "{malo:?} no debe pasar");
        }
    }

    #[test]
    fn el_metodo_del_aislamiento_para_rechazos_nunca_esta_permitido() {
        let js = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR")).join("isolation/index.js"),
        )
        .unwrap();
        assert!(js.contains("const METODO_RECHAZADO = 'orden.rechazada'"));
        assert!(!metodo_permitido("orden.rechazada"));
    }

    #[test]
    fn parametros_solo_objeto() {
        assert_eq!(validar_parametros(None).unwrap(), json!({}));
        assert_eq!(validar_parametros(Some(Value::Null)).unwrap(), json!({}));
        assert_eq!(
            validar_parametros(Some(json!({"a": 1}))).unwrap(),
            json!({"a": 1})
        );
        for malo in [json!([1]), json!("x"), json!(3), json!(true)] {
            assert_eq!(
                validar_parametros(Some(malo)).unwrap_err().codigo,
                COD_PARAMETROS
            );
        }
    }

    #[test]
    fn enlaces_externos_solo_http_y_https() {
        for bueno in [
            "https://example.com",
            "http://example.com/a?b=c#d",
            "HTTPS://Example.com/ruta",
        ] {
            assert!(validar_url_externa(bueno).is_ok(), "{bueno} debe pasar");
        }
        let largo = format!("https://example.com/{}", "a".repeat(MAX_URL));
        for malo in [
            "file:///C:/Windows/System32/calc.exe",
            "file://servidor/compartido/x.exe",
            "javascript:alert(1)",
            "JaVaScRiPt:alert(1)",
            "cmd:/c calc",
            "ms-msdt:/id PCWDiagnostic",
            "ms-settings:",
            "search-ms:query=x",
            "vbscript:msgbox(1)",
            "data:text/html,<script>alert(1)</script>",
            "\\\\servidor\\compartido\\x.exe",
            "C:\\Windows\\System32\\calc.exe",
            " https://example.com",
            "https://example.com/\nfile:///x",
            "https://usuario:clave@example.com",
            "https://",
            "httpx://example.com",
            "",
            largo.as_str(),
        ] {
            assert!(
                validar_url_externa(malo).is_err(),
                "{malo:?} debe rechazarse"
            );
        }
    }

    #[test]
    fn la_url_que_se_abre_es_la_normalizada() {
        // Las barras de mas se normalizan: lo que se abre sigue siendo http.
        assert_eq!(
            validar_url_externa("http:///ruta").unwrap().as_str(),
            "http://ruta/"
        );
        assert_eq!(
            validar_url_externa("HTTPS://Example.COM/x")
                .unwrap()
                .as_str(),
            "https://example.com/x"
        );
    }

    /// Recoge nombres de metodo del contrato: `method`/`metodo` con `const` o `enum`, y claves de `metodos`.
    fn recoger_metodos(v: &Value, fuera: &mut BTreeSet<String>) {
        match v {
            Value::Object(m) => {
                for (clave, valor) in m {
                    if clave == "method" || clave == "metodo" {
                        if let Some(c) = valor.get("const").and_then(Value::as_str) {
                            fuera.insert(c.to_string());
                        }
                        for e in valor
                            .get("enum")
                            .and_then(Value::as_array)
                            .into_iter()
                            .flatten()
                        {
                            if let Some(s) = e.as_str() {
                                fuera.insert(s.to_string());
                            }
                        }
                    }
                    if clave == "metodos" || clave == "x-metodos" {
                        if let Some(o) = valor.as_object() {
                            fuera.extend(o.keys().cloned());
                        }
                    }
                    recoger_metodos(valor, fuera);
                }
            }
            Value::Array(a) => a.iter().for_each(|x| recoger_metodos(x, fuera)),
            _ => {}
        }
    }

    #[test]
    fn lista_igual_que_contrato() {
        let ruta = Path::new(env!("CARGO_MANIFEST_DIR")).join("../contrato/app-rpc.schema.json");
        let Ok(texto) = std::fs::read_to_string(&ruta) else {
            eprintln!(
                "aviso: falta {} (lo entrega el lote A00); no se compara",
                ruta.display()
            );
            return;
        };
        let v: Value = serde_json::from_str(&texto).expect("contrato JSON valido");
        let mut del_contrato = BTreeSet::new();
        recoger_metodos(&v, &mut del_contrato);
        assert!(
            !del_contrato.is_empty(),
            "no se encontraron metodos en el contrato: ajusta recoger_metodos"
        );
        let de_rust: BTreeSet<String> = METODOS_PERMITIDOS.iter().map(|s| s.to_string()).collect();
        assert_eq!(
            de_rust, del_contrato,
            "METODOS_PERMITIDOS no coincide con el contrato"
        );
    }

    #[test]
    fn proyectos_registrados_solo_abre_rutas_del_registro() {
        let id = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let base = std::env::temp_dir().join(format!("certeza-proy-{}-{id}", std::process::id()));
        let proy_ok = base.join("uno");
        let proy_fuera = base.join("fuera");
        fs::create_dir_all(&proy_ok).unwrap();
        fs::create_dir_all(&proy_fuera).unwrap();
        let reg = base.join("proyectos.json");
        let contenido = json!([
            { "nombre": "Uno", "ruta": proy_ok.to_string_lossy() },
            { "nombre": "Inexistente", "ruta": base.join("no-existe").to_string_lossy() }
        ]);
        fs::write(&reg, contenido.to_string()).unwrap();

        let lista = leer_proyectos_desde(&reg);
        assert_eq!(lista.len(), 1);
        assert_eq!(lista[0].nombre, "Uno");

        assert!(buscar_proyecto_registrado(&reg, &proy_ok.to_string_lossy()).is_ok());
        assert_eq!(
            buscar_proyecto_registrado(&reg, &proy_fuera.to_string_lossy())
                .unwrap_err()
                .codigo,
            COD_PARAMETROS
        );

        let _ = fs::remove_dir_all(&base);
    }
}
