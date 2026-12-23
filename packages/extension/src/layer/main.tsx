import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "@teachonce/shared/tokens.css";
import "./layer.css";
import { LayerPage } from "./LayerPage";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <LayerPage />
  </StrictMode>,
);
