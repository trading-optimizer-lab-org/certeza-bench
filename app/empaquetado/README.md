# Empaquetar certeza-app

Prepara el runtime y el instalador en Windows x64, Linux x64 o macOS arm64/x64 según
la arquitectura de destino. Necesitas Python 3.10 actualizado, Node.js, Rust y las
[dependencias de Tauri](https://v2.tauri.app/start/prerequisites/) del sistema.

Desde la raíz del repositorio, construye los wheels locales sin extras y prepara los
recursos de Tauri. El script comprueba el SHA-256 de la [release fijada de Astral](https://github.com/astral-sh/python-build-standalone/releases/tag/20261026)
antes de extraerla. El Python extraído instala los dos wheels con pip sin índices ni
dependencias adicionales.

```sh
python -m pip wheel --no-deps --wheel-dir app/nucleo/build/wheels . ./app
python app/empaquetado/python_embebido.py --wheels app/nucleo/build/wheels
cd app/ui
npm ci
npm run build
cd ../nucleo
```

`--check` comprueba los cuatro destinos y `--plan --plataforma macos-arm64` muestra
la URL, la huella y las rutas previstas. Ambos funcionan sin conexión. Traslada
los dos wheels y el `.tar.gz` oficial al equipo aislado y usa `--desde <archivo.tar.gz>`
junto con `--wheels`. El tar oficial conserva la huella fijada. Para un archivo
reempaquetado, pasa `--sha256 <huella-verificada>` obtenida por un canal de confianza.
Un ZIP debe conservar la carpeta raíz `python/`, usar archivos regulares y mantener
el permiso de ejecución en Unix.

La preparación requiere un destino nuevo, por defecto `app/nucleo/build/python-embebido`.
Pasa a Tauri el `tauri.bundle.json` generado. Este añade la carpeta `python/` a los
recursos del instalador. Al arrancar, el núcleo busca allí el intérprete. En un
entorno de desarrollo sin los recursos, usa `CERTEZA_PYTHON` o el `python` del PATH.

## Windows

Desde `app/nucleo`, genera NSIS con el instalador predeterminado de Tauri.

```sh
npm exec --yes --package @tauri-apps/cli@2.12.6 -- tauri build --ci --no-sign --config build/python-embebido/tauri.bundle.json -- --locked
```

El instalador queda en `target/release/bundle/nsis/` o bajo `CARGO_TARGET_DIR` si
se ha configurado. En equipos sin conexión, instala previamente WebView2 Runtime.
Para distribuir, sustituye `OWNER` por el editor, firma el ejecutable y el
instalador con SignTool y verifica la firma. Puedes configurar la firma de NSIS
en Tauri o firmar el ejecutable antes de empaquetarlo y firmar después el instalador.

Para MSIX, prepara un directorio con `certeza.exe`, los recursos `python/` junto
al ejecutable y los PNG de `Assets/` que pide el manifiesto. Copia
`msix/AppxManifest.xml.tmpl` como `AppxManifest.xml`. Sustituye `OWNER`, haz coincidir
`Publisher` con el sujeto del certificado y ajusta la versión. En Windows 11,
`ExcludedDirectories` deja que `conectar` escriba la configuración que leen
Claude Desktop, Windsurf y Zed en AppData. La capacidad restringida
`unvirtualizedResources` exige revisión en Microsoft Store. Ajusta las exclusiones
si cambian la familia del paquete de Claude Store o las rutas de los clientes.
[Virtualización flexible en MSIX](https://learn.microsoft.com/en-us/windows/msix/desktop/flexible-virtualization).

Con el Windows SDK y el certificado ya instalado en el almacén, empaqueta, firma
con SHA-256 y verifica. Usa el servidor de sellado de tiempo de tu autoridad de
certificación.

```text
MakeAppx pack /d <carpeta-msix> /p certeza.msix
SignTool sign /fd SHA256 /sha1 <huella-certificado> /tr <URL-sellado> /td SHA256 certeza.msix
SignTool verify /pa /v certeza.msix
```

## macOS

Prepara el runtime en cada arquitectura y construye `--bundles app` pasando
el mismo `--config`. La app aparece en `target/release/bundle/macos/`. Firma
primero todo el código Mach-O bajo `certeza.app/Contents/Resources/python`,
incluidos el intérprete, las extensiones `.so` y las bibliotecas `.dylib`. Usa la
misma identidad Developer ID Application para esos archivos y para la app.
Aplica `--options runtime --timestamp` a cada firma y
`--entitlements ../empaquetado/macos/entitlements.plist` al firmar la app.
La plantilla conserva la validación de bibliotecas del hardened runtime.

Comprueba el resultado con `codesign --verify --deep --strict --verbose=2 certeza.app`.
Para distribuir fuera de App Store, notariza el paquete con `xcrun notarytool` y
adjunta el ticket con `xcrun stapler staple certeza.app`.
[Firma de aplicaciones macOS en Tauri](https://v2.tauri.app/distribute/sign/macos/).

## Linux

Construye en la distribución más antigua que quieras soportar. Desde
`app/nucleo`, usa `--bundles deb,appimage` y el mismo `--config`. El paquete DEB
usa `linux/certeza.desktop` para el lanzador y proporciona al cliente MCP una
ruta de Python que sigue disponible al cerrar la app. En AppImage, el montaje
del Python embebido dura lo que dura el proceso. Para distribuir un archivo con
firma separada, usa `gpg --armor --detach-sign <paquete>` y comprueba la firma con
`gpg --verify <paquete>.asc <paquete>`.
