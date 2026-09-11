/** Where the dashboard is served. Change for a deployed build. */
export const DASHBOARD_URL = "http://localhost:5173";

/** Origin form of DASHBOARD_URL, for content-script origin checks. */
export const DASHBOARD_ORIGIN = new URL(DASHBOARD_URL).origin;

/** Storage key holding the most recent recorded session (handoff payload). */
export const SESSION_STORAGE_KEY = "teachonce:last-session";

/** Storage key holding the live recorder state for the popup to read. */
export const STATE_STORAGE_KEY = "teachonce:recorder-state";

/** Storage key holding the on/off switch for the in-page recorder overlay. */
export const ENABLED_STORAGE_KEY = "teachonce:enabled";

/** postMessage tag the dashboard listens for. */
export const HANDOFF_MESSAGE = "teachonce:handoff";
