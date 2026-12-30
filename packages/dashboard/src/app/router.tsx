import { createBrowserRouter, Navigate } from "react-router-dom";

import { AppShell } from "./AppShell";
import { CrashScreen } from "./CrashScreen";
import { WorkflowLibraryScreen } from "@/features/library/WorkflowLibraryScreen";
import { TestLabScreen } from "@/features/test-lab/TestLabScreen";
import { DraftNewScreen } from "@/features/drafts/DraftNewScreen";
import { DraftScreen } from "@/features/drafts/DraftScreen";
import { UiPreviewScreen } from "@/features/ui-preview/UiPreviewScreen";

export const router = createBrowserRouter([
  {
    path: "/",
    element: <AppShell />,
    errorElement: <CrashScreen />,
    children: [
      { index: true, element: <Navigate to="/library" replace /> },
      /* The library stays on the left; the chosen workflow opens beside it. */
      {
        element: <WorkflowLibraryScreen />,
        children: [
          { path: "library", element: null },
          { path: "drafts/new", element: <DraftNewScreen /> },
          { path: "drafts/:draftId", element: <DraftScreen /> },
        ],
      },
      /* Test Lab predates Top Bar 56:3 and carries its own product header, so
         the shell must not draw a second one above it. */
      { path: "test-lab", element: <TestLabScreen />, handle: { ownChrome: true } },
      /* Scratch route for reviewing page-02 primitives; not a product screen. */
      { path: "ui", element: <UiPreviewScreen /> },
      { path: "*", element: <Navigate to="/library" replace /> },
    ],
  },
]);
