/*
 * Client for the approved-draft running, scheduling and account connection
 * endpoints (/api/v1). Screens map every status and error to plain words.
 */

import { call } from "./api";

export type RunTrigger = "manual" | "schedule";
export type RunStatus = "running" | "succeeded" | "failed";

export interface RunCounts {
  found: number;
  written: number;
  skipped: number;
}

export interface RunError {
  code: string;
  message: string;
}

export interface RunRecord {
  runId: string;
  draftId: string;
  trigger: RunTrigger;
  status: RunStatus;
  startedAt: string;
  finishedAt: string | null;
  counts: RunCounts | null;
  error: RunError | null;
  needsReview?: boolean;
}

export interface StartRunResponse {
  runId: string;
  status: RunStatus;
}

export interface ScheduleState {
  enabled: boolean;
  time: string;
  timezone: string;
  nextRunAt: string | null;
}

export type ConnectionApp = "gmail" | "excel" | "sheets";
export type ConnectionStatus = "connected" | "not_checked" | "not_connected" | "reconnect";

/* Whether access was given. `status` above is what earlier runs showed. */
export type GrantStatus = "unavailable" | "not_connected" | "granted" | "reconnect";

export interface ConnectionEntry {
  app: ConnectionApp;
  status: ConnectionStatus;
  grantStatus?: GrantStatus;
  account?: string;
}

export const startRun = (draftId: string, revision: number) =>
  call<StartRunResponse>(`/drafts/${encodeURIComponent(draftId)}/runs`, {
    method: "POST",
    body: JSON.stringify({ revision }),
  });

export const getRun = (runId: string) =>
  call<RunRecord>(`/runs/${encodeURIComponent(runId)}`);

export const listDraftRuns = (draftId: string, limit = 10) =>
  call<RunRecord[]>(
    `/drafts/${encodeURIComponent(draftId)}/runs?limit=${encodeURIComponent(String(limit))}`,
  );

export const acknowledgeRun = (runId: string) =>
  call<RunRecord>(`/runs/${encodeURIComponent(runId)}/acknowledge`, {
    method: "POST",
  });

export const getSchedule = (draftId: string) =>
  call<ScheduleState>(`/drafts/${encodeURIComponent(draftId)}/schedule`);

export const saveSchedule = (
  draftId: string,
  payload: { revision: number; enabled: boolean; time: string; timezone: string },
) =>
  call<ScheduleState>(`/drafts/${encodeURIComponent(draftId)}/schedule`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });

export const getConnections = () =>
  call<ConnectionEntry[]>("/connections");

/* The server ties a sign-in to a cookie, so both changes send it along. */
export const startConnection = (app: ConnectionApp, accountHint?: string) =>
  call<{ authorizeUrl: string }>(`/connections/${app}/start`, {
    method: "POST",
    credentials: "include",
    ...(accountHint ? { body: JSON.stringify({ accountHint }) } : {}),
  });

export const removeConnection = (app: ConnectionApp) =>
  call<void>(`/connections/${app}`, { method: "DELETE", credentials: "include" });
