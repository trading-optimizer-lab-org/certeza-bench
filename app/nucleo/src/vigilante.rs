//! Vigila la carpeta de memoria y avisa a la interfaz de los cambios externos.
//! Agrupa eventos con 300 ms de calma, ignora `.obsidian/`, `.git/` y `memoria/.mem/`,
//! descarta las escrituras propias por (ruta, sha256) y pasa a sondeo cada 3 s si `notify` falla.

use notify::{Config, EventKind, PollWatcher, RecommendedWatcher, RecursiveMode, Watcher};
use sha2::{Digest, Sha256};
use std::collections::{BTreeSet, HashMap};
use std::path::{Component, Path, PathBuf};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

pub const CALMA: Duration = Duration::from_millis(300);
pub const SONDEO: Duration = Duration::from_secs(3);
/// Cuanto dura el recuerdo de una escritura propia.
pub const VIDA_PROPIA: Duration = Duration::from_secs(10);
/// Por encima de este tamano no se calcula el hash: cuenta siempre como cambio.
const MAX_HASH: u64 = 20 * 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Modo {
    Nativo,
    Sondeo,
}

type Propias = Arc<Mutex<HashMap<String, (String, Instant)>>>;

pub struct Vigilante {
    // Al soltarlo se suelta el emisor del canal y el hilo de agrupado termina solo.
    _observador: Box<dyn Watcher + Send>,
    propias: Propias,
    pub modo: Modo,
}

/// Ruta relativa a la raiz con `/`, o `None` si queda fuera o es la propia raiz.
pub fn relativa(raices: &[PathBuf], ruta: &Path) -> Option<String> {
    for raiz in raices {
        if let Ok(resto) = ruta.strip_prefix(raiz) {
            let partes: Vec<String> = resto
                .components()
                .filter_map(|c| match c {
                    Component::Normal(s) => Some(s.to_string_lossy().into_owned()),
                    _ => None,
                })
                .collect();
            return if partes.is_empty() {
                None
            } else {
                Some(partes.join("/"))
            };
        }
    }
    None
}

pub fn es_ignorada(rel: &str) -> bool {
    let partes: Vec<&str> = rel.split('/').collect();
    partes.iter().any(|p| *p == ".git" || *p == ".obsidian")
        || (partes.len() >= 2 && partes[0] == "memoria" && partes[1] == ".mem")
}

pub fn sha256_archivo(ruta: &Path) -> Option<String> {
    let meta = std::fs::metadata(ruta).ok()?;
    if !meta.is_file() || meta.len() > MAX_HASH {
        return None;
    }
    let datos = std::fs::read(ruta).ok()?;
    Some(format!("{:x}", Sha256::digest(&datos)))
}

/// Filtra un lote de rutas absolutas y devuelve las relativas que hay que avisar, ordenadas y sin repetir.
fn filtrar_lote(raices: &[PathBuf], rutas: &BTreeSet<PathBuf>, propias: &Propias) -> Vec<String> {
    let mut propias = propias.lock().unwrap_or_else(|e| e.into_inner());
    let ahora = Instant::now();
    propias.retain(|_, (_, t)| ahora.duration_since(*t) < VIDA_PROPIA);
    let mut fuera = BTreeSet::new();
    for ruta in rutas {
        let Some(rel) = relativa(raices, ruta) else {
            continue;
        };
        if es_ignorada(&rel) {
            continue;
        }
        if let Some((sha, _)) = propias.get(&rel) {
            if sha256_archivo(ruta).as_deref() == Some(sha.as_str()) {
                continue;
            }
            propias.remove(&rel);
        }
        fuera.insert(rel);
    }
    fuera.into_iter().collect()
}

fn es_unc(ruta: &Path) -> bool {
    let s = ruta.to_string_lossy();
    (s.starts_with("\\\\") && !s.starts_with("\\\\?\\"))
        || s.starts_with("\\\\?\\UNC\\")
        || s.starts_with("//")
}

impl Vigilante {
    /// Empieza a vigilar `raiz`. `aviso` recibe las rutas relativas cambiadas tras cada lote.
    /// Con `forzar_sondeo`, o en rutas de red, usa sondeo cada 3 s.
    pub fn iniciar<F>(raiz: &Path, forzar_sondeo: bool, aviso: F) -> notify::Result<Self>
    where
        F: Fn(Vec<String>) + Send + 'static,
    {
        let mut raices = vec![raiz.to_path_buf()];
        if let Ok(c) = raiz.canonicalize() {
            if c != raiz {
                raices.push(c);
            }
        }
        let (tx, rx) = mpsc::channel::<notify::Result<notify::Event>>();

        let nativo = if forzar_sondeo || es_unc(raiz) {
            None
        } else {
            RecommendedWatcher::new(tx.clone(), Config::default())
                .and_then(|mut w| w.watch(raiz, RecursiveMode::Recursive).map(|_| w))
                .ok()
        };
        let (observador, modo): (Box<dyn Watcher + Send>, Modo) = match nativo {
            Some(w) => {
                drop(tx);
                (Box::new(w), Modo::Nativo)
            }
            None => {
                let mut w = PollWatcher::new(tx, Config::default().with_poll_interval(SONDEO))?;
                w.watch(raiz, RecursiveMode::Recursive)?;
                (Box::new(w), Modo::Sondeo)
            }
        };

        let propias: Propias = Arc::new(Mutex::new(HashMap::new()));
        let propias_hilo = propias.clone();
        thread::spawn(move || {
            let mut lote = BTreeSet::new();
            loop {
                let espera = if lote.is_empty() {
                    Duration::from_secs(3600)
                } else {
                    CALMA
                };
                match rx.recv_timeout(espera) {
                    Ok(Ok(ev)) => {
                        if !matches!(ev.kind, EventKind::Access(_)) {
                            lote.extend(ev.paths);
                        }
                    }
                    Ok(Err(_)) => {}
                    Err(RecvTimeoutError::Timeout) => {
                        if !lote.is_empty() {
                            let rutas = filtrar_lote(&raices, &lote, &propias_hilo);
                            lote.clear();
                            if !rutas.is_empty() {
                                aviso(rutas);
                            }
                        }
                    }
                    Err(RecvTimeoutError::Disconnected) => break,
                }
            }
        });
        Ok(Vigilante {
            _observador: observador,
            propias,
            modo,
        })
    }

    /// Apunta una escritura hecha por la propia app para no avisar de ella.
    /// `rel` es la ruta relativa a la raiz con `/`; `sha256` el hash en hexadecimal del contenido escrito.
    pub fn registrar_propia(&self, rel: &str, sha256: &str) {
        self.propias
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(
                rel.trim_start_matches('/').to_string(),
                (sha256.to_ascii_lowercase(), Instant::now()),
            );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::sync::mpsc::Receiver;

    struct CarpetaTemporal(PathBuf);
    impl CarpetaTemporal {
        fn nueva(nombre: &str) -> Self {
            let nanos = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos();
            let p = std::env::temp_dir().join(format!(
                "certeza-vig-{nombre}-{}-{nanos}",
                std::process::id()
            ));
            fs::create_dir_all(p.join("memoria/.mem")).unwrap();
            fs::create_dir_all(p.join(".obsidian")).unwrap();
            fs::create_dir_all(p.join(".git")).unwrap();
            fs::create_dir_all(p.join("notas")).unwrap();
            CarpetaTemporal(p)
        }
    }
    impl Drop for CarpetaTemporal {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn vigilar(raiz: &Path, sondeo: bool) -> (Vigilante, Receiver<Vec<String>>) {
        let (tx, rx) = mpsc::channel();
        let v = Vigilante::iniciar(raiz, sondeo, move |r| {
            let _ = tx.send(r);
        })
        .unwrap();
        (v, rx)
    }

    /// Junta los avisos que llegan hasta `espera` sin ninguno nuevo.
    fn recoger(rx: &Receiver<Vec<String>>, espera: Duration) -> BTreeSet<String> {
        let mut todo = BTreeSet::new();
        while let Ok(r) = rx.recv_timeout(espera) {
            todo.extend(r);
        }
        todo
    }

    #[test]
    fn rutas_ignoradas() {
        for si in [
            ".git/HEAD",
            ".obsidian/workspace.json",
            "memoria/.mem/indice.db",
            "sub/.git/x",
            "a/.obsidian",
        ] {
            assert!(es_ignorada(si), "{si}");
        }
        for no in [
            "notas/a.md",
            "memoria/estado.md",
            "memoria/mem.py",
            ".gitignore",
            "otra/memoria/.mem2/x",
            "x.obsidian",
        ] {
            assert!(!es_ignorada(no), "{no}");
        }
    }

    #[test]
    fn relativa_con_barras_normales() {
        let raiz = PathBuf::from("base");
        assert_eq!(
            relativa(
                std::slice::from_ref(&raiz),
                &raiz.join("notas").join("a.md")
            )
            .as_deref(),
            Some("notas/a.md")
        );
        assert_eq!(relativa(std::slice::from_ref(&raiz), &raiz), None);
        assert_eq!(relativa(&[raiz], Path::new("otra/a.md")), None);
    }

    #[test]
    fn deduplica_escrituras_propias_por_ruta_y_hash() {
        let c = CarpetaTemporal::nueva("dedup");
        let archivo = c.0.join("notas/a.md");
        fs::write(&archivo, "hola").unwrap();
        let propias: Propias = Arc::new(Mutex::new(HashMap::new()));
        let sha = sha256_archivo(&archivo).unwrap();
        propias
            .lock()
            .unwrap()
            .insert("notas/a.md".into(), (sha, Instant::now()));
        let lote: BTreeSet<PathBuf> = [
            archivo.clone(),
            c.0.join(".git/index"),
            c.0.join("notas/b.md"),
        ]
        .into_iter()
        .collect();
        assert_eq!(
            filtrar_lote(std::slice::from_ref(&c.0), &lote, &propias),
            vec!["notas/b.md".to_string()]
        );
        // Otro escritor cambia el contenido: ya no es propia y se avisa.
        fs::write(&archivo, "cambio externo").unwrap();
        assert_eq!(
            filtrar_lote(std::slice::from_ref(&c.0), &lote, &propias),
            vec!["notas/a.md", "notas/b.md"]
        );
        assert!(propias.lock().unwrap().is_empty());
    }

    #[test]
    fn rutas_de_red_van_a_sondeo() {
        assert!(es_unc(Path::new("\\\\servidor\\compartido")));
        assert!(es_unc(Path::new("\\\\?\\UNC\\servidor\\compartido")));
        assert!(!es_unc(Path::new("\\\\?\\C:\\datos")));
        assert!(!es_unc(Path::new("C:\\datos")));
    }

    fn comprobar_avisos(sondeo: bool, espera: Duration) {
        let c = CarpetaTemporal::nueva(if sondeo { "sondeo" } else { "nativo" });
        let (v, rx) = vigilar(&c.0, sondeo);
        assert_eq!(v.modo, if sondeo { Modo::Sondeo } else { Modo::Nativo });
        thread::sleep(Duration::from_millis(300));
        fs::write(c.0.join(".obsidian/workspace.json"), "{}").unwrap();
        fs::write(c.0.join("memoria/.mem/indice.db"), "x").unwrap();
        fs::write(c.0.join(".git/index"), "x").unwrap();
        let propia = c.0.join("notas/propia.md");
        fs::write(&propia, "escrita por la app").unwrap();
        v.registrar_propia("notas/propia.md", &sha256_archivo(&propia).unwrap());
        fs::write(c.0.join("notas/externa.md"), "escrita por otro").unwrap();
        let avisos = recoger(&rx, espera);
        assert!(avisos.contains("notas/externa.md"), "{avisos:?}");
        for no in [
            "notas/propia.md",
            ".obsidian/workspace.json",
            "memoria/.mem/indice.db",
            ".git/index",
        ] {
            assert!(!avisos.contains(no), "{no} no debe avisarse: {avisos:?}");
        }
    }

    #[test]
    fn avisa_cambios_externos_con_notify() {
        comprobar_avisos(false, Duration::from_secs(2));
    }

    #[test]
    fn avisa_cambios_externos_con_sondeo() {
        comprobar_avisos(true, Duration::from_secs(5));
    }

    #[test]
    fn agrupa_rafagas_en_un_aviso() {
        let c = CarpetaTemporal::nueva("rafaga");
        let (_v, rx) = vigilar(&c.0, false);
        thread::sleep(Duration::from_millis(300));
        for i in 0..20 {
            fs::write(c.0.join(format!("notas/n{i}.md")), "x").unwrap();
            thread::sleep(Duration::from_millis(10));
        }
        let primero = rx.recv_timeout(Duration::from_secs(3)).unwrap();
        let resto = recoger(&rx, Duration::from_secs(1));
        // Windows avisa tambien del cambio en la carpeta `notas`: solo se cuentan las notas.
        let es_nota = |r: &&String| r.ends_with(".md");
        let total: BTreeSet<String> = primero
            .iter()
            .chain(resto.iter())
            .filter(es_nota)
            .cloned()
            .collect();
        assert_eq!(total.len(), 20, "{total:?}");
        let en_primero = primero.iter().filter(es_nota).count();
        assert!(
            en_primero >= 15,
            "la rafaga debe llegar casi entera en un aviso: {en_primero}"
        );
    }
}
