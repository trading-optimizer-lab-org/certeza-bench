pub mod rpc;
pub mod sidecar;
pub mod vigilante;

use std::sync::Arc;
use tauri::Manager;

pub fn run() {
    let nucleo = Arc::new(rpc::Nucleo::nuevo());
    tauri::Builder::default()
        // El dialogo de carpetas se usa solo desde Rust: la ventana no recibe permisos del plugin.
        .plugin(tauri_plugin_dialog::init())
        .manage(nucleo)
        .invoke_handler(tauri::generate_handler![
            rpc::rpc,
            rpc::abrir_enlace_externo,
            rpc::seleccionar_carpeta,
            rpc::listar_proyectos,
            rpc::abrir_proyecto
        ])
        .build(tauri::generate_context!())
        .expect("no se pudo iniciar certeza")
        .run(|app, evento| {
            if let tauri::RunEvent::Exit = evento {
                app.state::<Arc<rpc::Nucleo>>().detener();
            }
        });
}
