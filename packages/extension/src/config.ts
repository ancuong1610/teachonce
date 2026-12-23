/** Where the dashboard is served. Change for a deployed build. */
export const DASHBOARD_URL = "http://localhost:5173";

/** Where the back-end API is served. Change for a deployed build. */
export const BACKEND_URL = "http://localhost:8000";

/** Origin form of DASHBOARD_URL, for content-script origin checks. */
export const DASHBOARD_ORIGIN = new URL(DASHBOARD_URL).origin;

/** Storage key holding the id of the most recent saved recording in IndexedDB. */
export const SAVED_SESSION_ID_KEY = "teachonce:saved-session-id";

/** Storage key holding the cleaned recording ready to upload/download. */
export const CLEANED_SESSION_STORAGE_KEY = "teachonce:cleaned-session";

/** Storage key holding the live recorder state for the side panel to read. */
export const STATE_STORAGE_KEY = "teachonce:recorder-state";

/** Storage key holding the current/last send status and outcome. */
export const SEND_STATE_STORAGE_KEY = "teachonce:send-state";

/** Storage key holding a one-line notice for the side panel (e.g. limit reached). */
export const NOTICE_STORAGE_KEY = "teachonce:recorder-notice";

/** Set once the user has closed the short how-to above the steps. */
export const STEPS_HINT_STORAGE_KEY = "teachonce:steps-hint-dismissed";

/** Storage key holding whether the in-page recorder toolbar is hidden to a corner pill. */
export const TOOLBAR_HIDDEN_KEY = "teachonce:toolbar-hidden";

/** Storage key for the workflow the dashboard set up but has not recorded yet. */
export const PENDING_WORKFLOW_KEY = "teachonce:pending-workflow";

/** postMessage tags between the dashboard page and the bridge. Same-origin only. */
export const PREPARE_MESSAGE = "teachonce:prepare";
export const PREPARED_MESSAGE = "teachonce:prepared";

/** Storage key for where the toolbar was moved to, one entry per site origin. */
export const TOOLBAR_POSITION_KEY = "teachonce:toolbar-position";

/** Storage key prefix holding removed screenshot ids per session in review. */
export const REMOVED_CAPTURES_KEY_PREFIX = "teachonce:removed-captures:";

export function removedCapturesStorageKey(sessionId: string): string {
  return `${REMOVED_CAPTURES_KEY_PREFIX}${sessionId}`;
}

/** Storage key prefix holding review edits (name, note, redactions, removed labels) per session. */
export const REVIEW_DRAFT_KEY_PREFIX = "teachonce:review-draft:";

export function reviewDraftStorageKey(sessionId: string): string {
  return `${REVIEW_DRAFT_KEY_PREFIX}${sessionId}`;
}

/** chrome.storage.session key describing which screenshot the injected layer should display. */
export const ACTIVE_LAYER_SESSION_KEY = "teachonce:active-layer";

/** DOM id for the single injected review layer iframe. */
export const REVIEW_LAYER_IFRAME_ID = "teachonce-review-layer";

/** Set once the first-time tour has been finished or skipped. */
export const TOUR_SEEN_STORAGE_KEY = "teachonce:tour-seen";
