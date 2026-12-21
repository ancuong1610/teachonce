import { createBrowserRouter, Navigate, useSearchParams } from "react-router-dom";

import { AppShell } from "./AppShell";
import { WorkflowLibraryScreen } from "@/features/library/WorkflowLibraryScreen";
import { TestLabScreen } from "@/features/test-lab/TestLabScreen";
import { DraftNewScreen } from "@/features/drafts/DraftNewScreen";
import { DraftScreen } from "@/features/drafts/DraftScreen";
import { UiPreviewScreen } from "@/features/ui-preview/UiPreviewScreen";

/* The recorder opens /library?recording=<id> after a recording is sent. That is
   the start of the review flow, so hand it on to the draft screen. */
function LibraryOrReview() {
  const [params] = useSearchParams();
  const recording = params.get("recording");
  if (recording) {
    return <Navigate to={`/drafts/new?recording=${encodeURIComponent(recording)}`} replace />;
  }
  return <WorkflowLibraryScreen />;
}

export const router = createBrowserRouter([
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <Navigate to="/library" replace /> },
      { path: "library", element: <LibraryOrReview /> },
      { path: "drafts/new", element: <DraftNewScreen /> },
      { path: "drafts/:draftId", element: <DraftScreen /> },
      /* Test Lab predates Top Bar 56:3 and carries its own product header, so
         the shell must not draw a second one above it. */
      { path: "test-lab", element: <TestLabScreen />, handle: { ownChrome: true } },
      /* Scratch route for reviewing page-02 primitives; not a product screen. */
      { path: "ui", element: <UiPreviewScreen /> },
      { path: "*", element: <Navigate to="/library" replace /> },
    ],
  },
]);
