import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/globals.css";

function App() {
  return <main className="grid min-h-dvh place-items-center">Meridian</main>;
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
