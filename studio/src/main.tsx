import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { Local } from "./pages/Local";
import { Published } from "./pages/Published";
import "./styles/fonts.css";
import "./styles/tokens.css";
import "./styles/app.css";
import "./styles/map.css";

// both now, used or not: loaded when a text needs them, they would tell the server of a Greek letter
// in a file of the user's
for (const letter of ["a", "γ"]) void document.fonts.load('13px "Inter Variable"', letter);

const root = document.getElementById("root");
if (root)
  createRoot(root).render(
    <StrictMode>
      {document.documentElement.dataset.page === "local" ? <Local /> : <Published />}
    </StrictMode>,
  );
