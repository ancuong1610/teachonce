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
      all_frames: true,
      // Chrome MV3 supports match_origin_as_fallback; @crxjs types omit it.
      match_origin_as_fallback: true,
    } as {
      matches: string[];
      js: string[];
      run_at: "document_idle";
      all_frames: boolean;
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
    "alarms",
  ],
  host_permissions: ["<all_urls>"],
  web_accessible_resources: [
    {
      resources: ["src/layer/index.html"],
      matches: ["<all_urls>"],
      use_dynamic_url: true,
    },
  ],
});
