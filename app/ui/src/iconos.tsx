export function Marca() {
  return (
    <svg className="marca-logo" viewBox="0 0 32 32" width="31" height="31" fill="currentColor" aria-hidden="true">
      <path d="M16 1.8a14.2 14.2 0 1 0 13.3 19.1c-4.1 3.8-10.3 4.7-15.1 1.8-4.8-2.9-6.2-9-3.5-13.9C13.2 4.4 19 2.7 24 4.3A14 14 0 0 0 16 1.8Z" />
      <path d="M13 17.1c4-8.6 9.1-10.7 17.2-10.7-2 7.5-6.7 12.7-14.9 13.4l9.1-9.3Z" />
    </svg>
  );
}

const TRAZOS = {
  sol: "M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.5 1.5 M17.5 17.5 19 19 M5 19l1.5-1.5 M17.5 6.5 19 5",
  luna: "M20.5 14.4A9 9 0 0 1 9.6 3.5a9 9 0 1 0 10.9 10.9Z",
  idioma: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M3 12h18 M12 3c-5 4-5 14 0 18 5-4 5-14 0-18Z",
  vocabulario: "M2 19 8 5l6 14 M4.3 14h7.4 M21 19v-8 M21 15a3.5 4 0 1 0-7 0 3.5 4 0 1 0 7 0Z",
  desplegar: "m7 10 5 5 5-5",
  inspector: "M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2Z M15 4v16",
  lista: "M4 6h.1 M4 12h.1 M4 18h.1 M9 6h11 M9 12h11 M9 18h11",
  editar: "m4 16 12-12a2 2 0 0 1 3 0l1 1a2 2 0 0 1 0 3L8 20l-5 1z M14 6l4 4",
  vista: "M2 12q10-15 20 0-10 15-20 0 M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  archivo: "M12 20H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h8l5 5v2 M14 3v5h5 M19 15.5a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0 M18 18l3 3",
  cerrar: "M6 6l12 12 M6 18 18 6",
  ajustes: "M3 7h3m5 0h10M3 17h10m5 0h3 M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0 M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  notas: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5 M9 13h6 M9 17h4",
  bandeja: "M3 13h5l1.5 2.5h5L16 13h5 M5.5 5.6 3 13v5a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-5l-2.5-7.4A2 2 0 0 0 16.6 4H7.4a2 2 0 0 0-1.9 1.6z",
  preguntas: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M9.4 9.2a2.7 2.7 0 0 1 5.2.9c0 1.8-2.6 2.4-2.6 2.4 M12 16.5h.01",
  decisiones: "M9 11.5l2.5 2.5L20 5.5 M20 12v6a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9",
  privacidad: "M12 21s7-3.5 7-9V5.5L12 3 5 5.5V12c0 5.5 7 9 7 9z M9.5 12l1.8 1.8 3.4-3.6",
  conectar: "M9 3v5 M15 3v5 M6 8h12v3a6 6 0 0 1-12 0z M12 17v4",
  buscar: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14z M20 20l-4-4",
  mas: "M12 5v14 M5 12h14",
  subir: "M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3 M16 8l-4-4-4 4 M12 4v11",
  carpeta: "M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  documento: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5",
  enlace: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1 M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
  reloj: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M12 7v5l3 2",
  aviso: "M12 4 2.8 19.5h18.4z M12 10v4.5 M12 17.5h.01",
} as const;

export type NombreIcono = keyof typeof TRAZOS;

export function Icono({ nombre, tamano = 16 }: { nombre: NombreIcono; tamano?: number }) {
  return (
    <svg
      className="icono"
      width={tamano}
      height={tamano}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d={TRAZOS[nombre]} />
    </svg>
  );
}
