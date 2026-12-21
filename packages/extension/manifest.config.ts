import { defineManifest } from "@crxjs/vite-plugin";

export default defineManifest({
  manifest_version: 3,
  name: "TeachOnce Recorder",
  description:
    "Record a repetitive task as a redacted rrweb session and review it in the Chrome side panel.",
  version: "0.1.0",
  icons: {
    "16": "icons/icon-16.png",
    "48": "icons/icon-48.png",
    "128": "icons/icon-128.png",
  },
  action: {
    default_title: "TeachOnce Recorder — open the side panel",
  },
  side_panel: {
    default_path: "src/sidepanel/index.html",
  },
  background: {
    service_worker: "src/background.ts",
    type: "module",
  },
  content_scripts: [
    {
      matches: ["<all_urls>"],
      js: ["src/content/main.tsx"],
      run_at: "document_idle",
      all_frames: false,
    },
  ],
  permissions: [
    "storage",
    "unlimitedStorage",
    "scripting",
    "activeTab",
    "tabs",
    "downloads",
    "sidePanel",
    "offscreen",
  ],
  host_permissions: ["<all_urls>"],
});
