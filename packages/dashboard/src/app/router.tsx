import { createBrowserRouter, Navigate } from "react-router-dom";

import { AppShell } from "./AppShell";
import { WorkflowLibraryScreen } from "@/features/library/WorkflowLibraryScreen";
import { TestLabScreen } from "@/features/test-lab/TestLabScreen";
import { UiPreviewScreen } from "@/features/ui-preview/UiPreviewScreen";

export const router = createBrowserRouter([
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <Navigate to="/library" replace /> },
      { path: "library", element: <WorkflowLibraryScreen /> },
      { path: "test-lab", element: <TestLabScreen /> },
      /* Scratch route for reviewing page-02 primitives; not a product screen. */
      { path: "ui", element: <UiPreviewScreen /> },
      { path: "*", element: <Navigate to="/library" replace /> },
    ],
  },
]);
