import { type ReactNode, StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/fonts.css";
import "./styles/tokens.css";
import "./styles/app.css";

// both now, used or not: loaded when a text needs them, they would tell the server of a Greek letter
// in a file of the user's
for (const letter of ["a", "γ"]) void document.fonts.load('13px "Inter Variable"', letter);

/** Show `page`, one of the two of Studio. */
export function start(page: ReactNode) {
  const root = document.getElementById("root");
  if (root) createRoot(root).render(<StrictMode>{page}</StrictMode>);
}
