fn main() {
    // Declarar las ordenes propias obliga a concederlas una a una en capabilities/.
    let manifiesto = tauri_build::AppManifest::new().commands(&[
        "rpc",
        "abrir_enlace_externo",
        "seleccionar_carpeta",
        "listar_proyectos",
        "abrir_proyecto",
    ]);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifiesto))
        .expect("fallo al preparar el nucleo de Tauri");
}
