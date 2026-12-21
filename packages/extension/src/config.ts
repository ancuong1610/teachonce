/** Where the dashboard is served. Change for a deployed build. */
export const DASHBOARD_URL = "http://localhost:5173";

/** Where the back-end API is served. Change for a deployed build. */
export const BACKEND_URL = "http://localhost:8000";

/** Origin form of DASHBOARD_URL, for content-script origin checks. */
export const DASHBOARD_ORIGIN = new URL(DASHBOARD_URL).origin;

/** Storage key holding the most recent recorded session (handoff payload). */
export const SESSION_STORAGE_KEY = "teachonce:last-session";

/** Storage key holding the live recorder state for the popup to read. */
export const STATE_STORAGE_KEY = "teachonce:recorder-state";

/** Storage key holding the current/last send status and outcome for the side panel. */
export const SEND_STATE_STORAGE_KEY = "teachonce:send-state";

/** Storage key holding the on/off switch for the in-page recorder overlay. */
export const ENABLED_STORAGE_KEY = "teachonce:enabled";

/** postMessage tag the dashboard listens for. */
export const HANDOFF_MESSAGE = "teachonce:handoff";

/** Storage key for the workflow the dashboard set up but has not recorded yet. */
export const PENDING_WORKFLOW_KEY = "teachonce:pending-workflow";

/** postMessage tags between the dashboard page and the bridge. Same-origin only. */
export const PREPARE_MESSAGE = "teachonce:prepare";
export const PREPARED_MESSAGE = "teachonce:prepared";

/** Storage key for where the toolbar was moved to, one entry per site origin. */
export const TOOLBAR_POSITION_KEY = "teachonce:toolbar-position";
