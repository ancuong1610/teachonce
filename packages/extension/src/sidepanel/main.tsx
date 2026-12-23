import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "@teachonce/shared/tokens.css";
import "./sidepanel.css";
import { SidePanel } from "./SidePanel";
import { TourHost } from "./Tour";

const el = document.getElementById("root");
if (!el) throw new Error("#root not found");

createRoot(el).render(
  <StrictMode>
    <TourHost>
      <SidePanel />
    </TourHost>
  </StrictMode>,
);
