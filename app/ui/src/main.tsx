import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { crearCliente } from "./api/cliente";
import { crearTransporteFalso } from "./api/transporte-falso";
import { crearTransporteTauri } from "./api/transporte-tauri";
import "./estilos.css";

const raiz = document.getElementById("raiz");
if (!raiz) throw new Error("Falta el elemento #raiz en index.html");

// Dentro de la app de escritorio habla con el proceso Python; en el navegador, con datos de demostración.
const transporte = window.__TAURI_INTERNALS__ ? crearTransporteTauri() : crearTransporteFalso();

createRoot(raiz).render(
  <StrictMode>
    <App cliente={crearCliente(transporte)} />
  </StrictMode>,
);
