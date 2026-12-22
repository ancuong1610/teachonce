import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "@teachonce/shared/tokens.css";
import "./review.css";
import { ReviewPage } from "./ReviewPage";

const el = document.getElementById("root");
if (!el) throw new Error("#root not found");

createRoot(el).render(
  <StrictMode>
    <ReviewPage />
  </StrictMode>,
);
