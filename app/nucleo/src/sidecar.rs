//! Ciclo de vida del proceso Python `certeza_app.rpc`: JSON-RPC 2.0 linea a linea por stdin/stdout,
//! plazo por llamada, reinicio acotado si muere y cierre limpio al soltarlo (sin procesos huerfanos).

use serde::Serialize;
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::Path;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

/// Tope de una linea de respuesta. El motor limita los binarios a 20 MB; base64 los infla un tercio.
pub const MAX_LINEA: u64 = 32 * 1024 * 1024;

pub const COD_METODO_NO_PERMITIDO: i64 = -32601;
pub const COD_PARAMETROS: i64 = -32602;
pub const COD_CAIDO: i64 = -32000;
pub const COD_PLAZO: i64 = -32001;
pub const COD_ARRANQUE: i64 = -32002;
pub const COD_REINICIOS: i64 = -32003;
pub const COD_PROTOCOLO: i64 = -32004;
pub const COD_LOCAL: i64 = -32005;

/// Error que recibe la interfaz. Los del motor llegan tal cual; los locales usan codigos -320xx.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ErrorRpc {
    pub codigo: i64,
    pub mensaje: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub datos: Option<Value>,
}

impl ErrorRpc {
    pub fn nuevo(codigo: i64, mensaje: impl Into<String>) -> Self {
        ErrorRpc {
            codigo,
            mensaje: mensaje.into(),
            datos: None,
        }
    }
}

impl std::fmt::Display for ErrorRpc {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{} ({})", self.mensaje, self.codigo)
    }
}

#[derive(Clone, Debug)]
pub struct Config {
    pub programa: String,
    pub args: Vec<String>,
    pub plazo: Duration,
    /// Arranques permitidos dentro de `ventana`, contando el primero.
    pub max_arranques: usize,
    pub ventana: Duration,
}

impl Config {
    /// `python -I -X utf8 -m certeza_app.rpc [--carpeta <dir>]`. `CERTEZA_PYTHON` cambia el interprete.
    pub fn python(carpeta: Option<&Path>) -> Self {
        let programa = std::env::var("CERTEZA_PYTHON").unwrap_or_else(|_| "python".to_string());
        let mut args: Vec<String> = ["-I", "-X", "utf8", "-m", "certeza_app.rpc"]
            .iter()
            .map(|s| s.to_string())
            .collect();
        if let Some(c) = carpeta {
            args.push("--carpeta".to_string());
            args.push(c.to_string_lossy().into_owned());
        }
        Config {
            programa,
            args,
            plazo: Duration::from_secs(30),
            max_arranques: 4,
            ventana: Duration::from_secs(60),
        }
    }
}

struct Proceso {
    hijo: Child,
    entrada: ChildStdin,
    lineas: Receiver<Result<String, String>>,
}

struct Interior {
    cfg: Config,
    proceso: Option<Proceso>,
    siguiente_id: u64,
    arranques: Vec<Instant>,
}

pub struct Sidecar {
    interior: Mutex<Interior>,
}

fn lanzar(cfg: &Config) -> Result<Proceso, ErrorRpc> {
    let mut orden = Command::new(&cfg.programa);
    orden
        .args(&cfg.args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        orden.creation_flags(CREATE_NO_WINDOW);
    }
    let mut hijo = orden
        .spawn()
        .map_err(|e| ErrorRpc::nuevo(COD_ARRANQUE, format!("no se pudo arrancar el motor: {e}")))?;
    let salida = hijo.stdout.take().expect("stdout con tuberia");
    let errores = hijo.stderr.take().expect("stderr con tuberia");
    let entrada = hijo.stdin.take().expect("stdin con tuberia");

    let (tx, lineas) = mpsc::channel();
    thread::spawn(move || {
        let mut lector = BufReader::new(salida);
        loop {
            let mut buf = Vec::new();
            match (&mut lector).take(MAX_LINEA).read_until(b'\n', &mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    if n as u64 >= MAX_LINEA && !buf.ends_with(b"\n") {
                        let _ = tx.send(Err("respuesta del motor demasiado larga".to_string()));
                        break;
                    }
                    let linea = String::from_utf8(buf)
                        .map_err(|_| "respuesta del motor no es UTF-8".to_string());
                    if tx.send(linea).is_err() {
                        break;
                    }
                }
            }
        }
    });
    // stderr se vacia siempre para que el hijo no se bloquee. Solo se muestra en desarrollo:
    // los registros de la app no deben guardar texto de notas.
    thread::spawn(move || {
        for linea in BufReader::new(errores).lines() {
            match linea {
                Ok(l) if cfg!(debug_assertions) => eprintln!("[certeza_app] {l}"),
                Ok(_) => {}
                Err(_) => break,
            }
        }
    });
    Ok(Proceso {
        hijo,
        entrada,
        lineas,
    })
}

/// Cierra stdin para que el motor salga solo; si no sale dentro de `gracia`, lo mata.
fn terminar(p: Proceso, gracia: Duration) {
    let Proceso {
        mut hijo,
        entrada,
        lineas,
    } = p;
    drop(entrada);
    drop(lineas);
    let fin = Instant::now() + gracia;
    while Instant::now() < fin {
        if let Ok(Some(_)) = hijo.try_wait() {
            return;
        }
        thread::sleep(Duration::from_millis(20));
    }
    let _ = hijo.kill();
    let _ = hijo.wait();
}

impl Interior {
    fn asegurar_vivo(&mut self) -> Result<(), ErrorRpc> {
        if let Some(p) = self.proceso.as_mut() {
            if let Ok(None) = p.hijo.try_wait() {
                return Ok(());
            }
            terminar(self.proceso.take().unwrap(), Duration::ZERO);
        }
        let ahora = Instant::now();
        let ventana = self.cfg.ventana;
        self.arranques
            .retain(|t| ahora.duration_since(*t) < ventana);
        if self.arranques.len() >= self.cfg.max_arranques {
            return Err(ErrorRpc::nuevo(
                COD_REINICIOS,
                "el motor se ha caido demasiadas veces seguidas; espera un minuto o reinicia la app",
            ));
        }
        self.arranques.push(ahora);
        self.proceso = Some(lanzar(&self.cfg)?);
        Ok(())
    }
}

impl Sidecar {
    pub fn nuevo(cfg: Config) -> Self {
        Sidecar {
            interior: Mutex::new(Interior {
                cfg,
                proceso: None,
                siguiente_id: 0,
                arranques: Vec::new(),
            }),
        }
    }

    fn bloquear(&self) -> std::sync::MutexGuard<'_, Interior> {
        self.interior.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Envia una peticion y espera su respuesta. Arranca o reinicia el motor si hace falta.
    /// Si vence el plazo, el motor se mata: su estado ya no es fiable y la siguiente llamada lo relanza.
    pub fn llamar(&self, metodo: &str, parametros: Value) -> Result<Value, ErrorRpc> {
        let mut i = self.bloquear();
        i.asegurar_vivo()?;
        i.siguiente_id += 1;
        let id = i.siguiente_id;
        let plazo = i.cfg.plazo;
        let mut p = i.proceso.take().expect("proceso vivo");
        let peticion = json!({"jsonrpc": "2.0", "id": id, "method": metodo, "params": parametros});
        let mut linea = peticion.to_string();
        linea.push('\n');
        if let Err(e) = p
            .entrada
            .write_all(linea.as_bytes())
            .and_then(|_| p.entrada.flush())
        {
            terminar(p, Duration::ZERO);
            return Err(ErrorRpc::nuevo(
                COD_CAIDO,
                format!("el motor no acepta peticiones: {e}"),
            ));
        }
        let limite = Instant::now() + plazo;
        loop {
            let resta = limite.saturating_duration_since(Instant::now());
            match p.lineas.recv_timeout(resta) {
                Ok(Ok(texto)) => {
                    // Lineas que no son JSON o de otra peticion se ignoran; el plazo acota la espera.
                    let Ok(v) = serde_json::from_str::<Value>(texto.trim()) else {
                        continue;
                    };
                    if v.get("id") != Some(&json!(id)) {
                        continue;
                    }
                    i.proceso = Some(p);
                    if let Some(err) = v.get("error") {
                        return Err(ErrorRpc {
                            codigo: err
                                .get("code")
                                .and_then(Value::as_i64)
                                .unwrap_or(COD_PROTOCOLO),
                            mensaje: err
                                .get("message")
                                .and_then(Value::as_str)
                                .unwrap_or("error del motor")
                                .to_string(),
                            datos: err.get("data").cloned(),
                        });
                    }
                    return v.get("result").cloned().ok_or_else(|| {
                        ErrorRpc::nuevo(COD_PROTOCOLO, "respuesta del motor sin result")
                    });
                }
                Ok(Err(m)) => {
                    terminar(p, Duration::ZERO);
                    return Err(ErrorRpc::nuevo(COD_PROTOCOLO, m));
                }
                Err(RecvTimeoutError::Timeout) => {
                    terminar(p, Duration::ZERO);
                    return Err(ErrorRpc::nuevo(
                        COD_PLAZO,
                        format!("el motor no respondio en {} s", plazo.as_secs()),
                    ));
                }
                Err(RecvTimeoutError::Disconnected) => {
                    terminar(p, Duration::ZERO);
                    return Err(ErrorRpc::nuevo(COD_CAIDO, "el motor se ha cerrado"));
                }
            }
        }
    }

    /// Cambia la configuracion (por ejemplo la carpeta) y cierra el proceso actual.
    /// El siguiente `llamar` arranca uno nuevo.
    pub fn reconfigurar(&self, cfg: Config) {
        let mut i = self.bloquear();
        if let Some(p) = i.proceso.take() {
            terminar(p, Duration::from_secs(2));
        }
        i.cfg = cfg;
        i.arranques.clear();
    }

    pub fn detener(&self) {
        let mut i = self.bloquear();
        if let Some(p) = i.proceso.take() {
            terminar(p, Duration::from_secs(2));
        }
    }

    pub fn pid(&self) -> Option<u32> {
        self.bloquear().proceso.as_ref().map(|p| p.hijo.id())
    }
}

impl Drop for Sidecar {
    fn drop(&mut self) {
        self.detener();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Motor falso en Python: responde eco; `dormir` no contesta; `morir` sale; `ruido` mete basura antes.
    const MOTOR_FALSO: &str = r#"
import sys, json, time
for linea in sys.stdin:
    m = json.loads(linea)
    if m["method"] == "dormir":
        time.sleep(60)
    if m["method"] == "morir":
        sys.exit(3)
    if m["method"] == "ruido":
        print("esto no es json", flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": -1, "result": "otra"}), flush=True)
    if m["method"] == "fallar":
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32010, "message": "mal"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"eco": m["params"], "metodo": m["method"]}}), flush=True)
"#;

    fn python() -> String {
        std::env::var("CERTEZA_PYTHON").unwrap_or_else(|_| "python".to_string())
    }

    fn falso(plazo_ms: u64) -> Sidecar {
        Sidecar::nuevo(Config {
            programa: python(),
            args: vec![
                "-I".into(),
                "-X".into(),
                "utf8".into(),
                "-c".into(),
                MOTOR_FALSO.into(),
            ],
            plazo: Duration::from_millis(plazo_ms),
            max_arranques: 3,
            ventana: Duration::from_secs(60),
        })
    }

    fn sigue_vivo(pid: u32) -> bool {
        if cfg!(windows) {
            let out = Command::new("tasklist")
                .args(["/FI", &format!("PID eq {pid}"), "/NH"])
                .output()
                .unwrap();
            String::from_utf8_lossy(&out.stdout).contains(&pid.to_string())
        } else {
            Command::new("kill")
                .args(["-0", &pid.to_string()])
                .status()
                .map(|s| s.success())
                .unwrap_or(false)
        }
    }

    #[test]
    fn eco_por_json_rpc_y_utf8() {
        let s = falso(10_000);
        let r = s
            .llamar("sistema.info", json!({"texto": "año ñandú €"}))
            .unwrap();
        assert_eq!(r["eco"]["texto"], "año ñandú €");
        assert_eq!(r["metodo"], "sistema.info");
        let pid = s.pid().unwrap();
        s.llamar("sistema.info", json!({})).unwrap();
        assert_eq!(
            s.pid(),
            Some(pid),
            "el mismo proceso atiende varias llamadas"
        );
    }

    #[test]
    fn ignora_ruido_y_respuestas_de_otro_id() {
        let s = falso(10_000);
        let r = s.llamar("ruido", json!({"a": 1})).unwrap();
        assert_eq!(r["eco"]["a"], 1);
    }

    #[test]
    fn error_del_motor_llega_con_su_codigo() {
        let s = falso(10_000);
        let e = s.llamar("fallar", json!({})).unwrap_err();
        assert_eq!((e.codigo, e.mensaje.as_str()), (-32010, "mal"));
        assert!(
            s.llamar("sistema.info", json!({})).is_ok(),
            "un error remoto no mata el motor"
        );
    }

    #[test]
    fn plazo_vencido_mata_el_proceso_y_el_siguiente_arranca_otro() {
        let s = falso(1_500);
        s.llamar("sistema.info", json!({})).unwrap();
        let pid = s.pid().unwrap();
        let t = Instant::now();
        let e = s.llamar("dormir", json!({})).unwrap_err();
        assert_eq!(e.codigo, COD_PLAZO);
        assert!(t.elapsed() < Duration::from_secs(5));
        assert!(!sigue_vivo(pid), "el proceso colgado debe morir");
        s.llamar("sistema.info", json!({})).unwrap();
        assert_ne!(s.pid(), Some(pid));
    }

    #[test]
    fn reinicia_si_muere_y_corta_tras_demasiadas_caidas() {
        let s = falso(10_000);
        for _ in 0..3 {
            assert_eq!(s.llamar("morir", json!({})).unwrap_err().codigo, COD_CAIDO);
        }
        assert_eq!(
            s.llamar("sistema.info", json!({})).unwrap_err().codigo,
            COD_REINICIOS
        );
    }

    #[test]
    fn soltar_el_sidecar_no_deja_huerfanos() {
        let s = falso(10_000);
        s.llamar("sistema.info", json!({})).unwrap();
        let pid = s.pid().unwrap();
        assert!(sigue_vivo(pid));
        drop(s);
        assert!(!sigue_vivo(pid), "Drop debe cerrar el motor");
    }

    #[test]
    fn programa_inexistente_da_error_de_arranque() {
        let s = Sidecar::nuevo(Config {
            programa: "no-existe-este-programa-certeza".into(),
            args: vec![],
            plazo: Duration::from_secs(1),
            max_arranques: 3,
            ventana: Duration::from_secs(60),
        });
        assert_eq!(
            s.llamar("sistema.info", json!({})).unwrap_err().codigo,
            COD_ARRANQUE
        );
    }

    #[test]
    fn config_python_va_aislado_y_con_carpeta() {
        let c = Config::python(Some(Path::new("mi carpeta")));
        assert_eq!(&c.args[..5], &["-I", "-X", "utf8", "-m", "certeza_app.rpc"]);
        assert_eq!(&c.args[5..], &["--carpeta", "mi carpeta"]);
        assert!(!Config::python(None).args.iter().any(|a| a == "--carpeta"));
    }
}
