// Sin consola en Windows en la version final.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    certeza_nucleo::run();
}
