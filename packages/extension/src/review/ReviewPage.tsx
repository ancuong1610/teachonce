import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  Button,
  EvidenceInspector,
  EvidenceThumbnail,
  MAX_TASK_DESCRIPTION_LENGTH,
  StatusPill,
  TextAreaField,
  cleanMultiStreamSessionInBrowser,
  computeVisibleLabelsMultiStreamInBrowser,
  type CaptureFrameMetadata,
  type CaptureMarker,
  type CensorRegion,
  type ExtensionMessage,
  type InspectorMode,
  type RecordedSession,
  type RecordingStream,
  type SendState,
} from "@teachonce/shared";

import {
  CLEANED_SESSION_STORAGE_KEY,
  DASHBOARD_URL,
  SEND_STATE_STORAGE_KEY,
} from "../config";
import { loadRawRecording } from "../recordingDb";
import { IDLE_SEND_STATE } from "../sendFlow";
import { normalizeStaleSendingState } from "../sessionStorage";
import {
  MAX_UPLOAD_JSON_BYTES,
  SEND_UNCONFIRMED_MESSAGE,
  UPLOAD_TIMEOUT_MS,
  errorMessage,
} from "../upload";
import {
  filterRemovedCaptureEvents,
  loadRemovedCaptureIds,
  saveRemovedCaptureIds,
} from "./removedCaptures";
import styles from "./ReviewPage.module.css";

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

interface ActiveCapture {
  phaseId: string;
  phaseIndex: number;
  phaseTitle: string;
  captureIndex: number; // 0-based within phase captures
}

type LoadStatus = "loading" | "ready" | "empty";

const SEND_GUARD_TIMEOUT_MS = UPLOAD_TIMEOUT_MS + 5_000;

function matchesSession(state: SendState | undefined, sessionId: string): boolean {
  if (!state) return false;
  if (state.phase === "idle") return true;
  if (state.phase === "sending" || state.phase === "sent") {
    return state.sessionId === sessionId;
  }
  return !state.sessionId || state.sessionId === sessionId;
}

export function ReviewPage() {
  const sessionIdParam = useMemo(
    () => new URLSearchParams(window.location.search).get("session"),
    [],
  );

  const [loadStatus, setLoadStatus] = useState<LoadStatus>(
    sessionIdParam ? "loading" : "empty",
  );
  const [session, setSession] = useState<RecordedSession | null>(null);
  const [streams, setStreams] = useState<RecordingStream[]>([]);
  const [captureMetaById, setCaptureMetaById] = useState<Record<string, CaptureFrameMetadata>>({});
  const [customEvents, setCustomEvents] = useState<unknown[]>([]);
  const [workflowName, setWorkflowName] = useState("");
  const [taskDescription, setTaskDescription] = useState("");
  const [redactions, setRedactions] = useState<Record<string, CensorRegion[]>>({});
  const [removedCaptureIds, setRemovedCaptureIds] = useState<Set<string>>(() => new Set());
  const [availableLabels, setAvailableLabels] = useState<string[]>([]);
  const [removedLabels, setRemovedLabels] = useState<Set<string>>(() => new Set());
  const [active, setActive] = useState<ActiveCapture | null>(null);
  const [inspectorMode, setInspectorMode] = useState<InspectorMode>("editing");
  const [cleaning, setCleaning] = useState(false);
  const [cleanError, setCleanError] = useState<string | null>(null);
  const [downloadMessage, setDownloadMessage] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [discarded, setDiscarded] = useState(false);
  const [sendState, setSendState] = useState<SendState>(IDLE_SEND_STATE);
  const [sentSnapshot, setSentSnapshot] = useState<{
    handoffUrl: string;
  } | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!sessionIdParam) {
      setLoadStatus("empty");
      setSession(null);
      return;
    }

    let cancelled = false;
    setLoadStatus("loading");
    setCleanError(null);

    void Promise.all([
      loadRawRecording(sessionIdParam),
      chrome.storage.local.get(SEND_STATE_STORAGE_KEY),
      loadRemovedCaptureIds(sessionIdParam),
    ])
      .then(([loaded, store, persistedRemoved]) => {
        if (cancelled) return;
        const storedSend = store[SEND_STATE_STORAGE_KEY] as SendState | undefined;

        if (storedSend && matchesSession(storedSend, sessionIdParam)) {
          const stale = normalizeStaleSendingState(storedSend);
          if (stale) {
            setSendState(stale);
            void chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: stale });
          } else {
            setSendState(storedSend);
          }
        } else {
          setSendState(IDLE_SEND_STATE);
        }

        if (!loaded || loaded.session.id !== sessionIdParam) {
          setSession(null);
          setStreams([]);
          setCaptureMetaById({});
          setCustomEvents([]);
          setLoadStatus("empty");
          return;
        }

        setSession(loaded.session);
        setRemovedCaptureIds(persistedRemoved);
        setStreams(loaded.streams);
        setCaptureMetaById(loaded.captureMetaById);
        setCustomEvents(loaded.recording.customEvents ?? []);
        setWorkflowName(loaded.session.workflowName);
        setTaskDescription(loaded.session.review?.taskDescription ?? "");
        setLoadStatus("ready");
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setCleanError(`Could not read recording from extension storage: ${errorMessage(e)}`);
        setLoadStatus("empty");
      });

    const onChange = (
      changes: Record<string, chrome.storage.StorageChange>,
      area: string,
    ) => {
      if (area !== "local") return;
      if (changes[SEND_STATE_STORAGE_KEY]) {
        const next =
          (changes[SEND_STATE_STORAGE_KEY].newValue as SendState | undefined) ??
          IDLE_SEND_STATE;
        if (matchesSession(next, sessionIdParam)) {
          setSendState(next);
        }
      }
    };

    chrome.storage.onChanged.addListener(onChange);
    return () => {
      cancelled = true;
      chrome.storage.onChanged.removeListener(onChange);
    };
  }, [sessionIdParam]);

  // Recover if a "sending" state becomes stale while the review page stays open.
  useEffect(() => {
    if (sendState.phase !== "sending") return;
    const id = window.setInterval(() => {
      const stale = normalizeStaleSendingState(sendState);
      if (stale) {
        setSendState(stale);
        void chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: stale });
      }
    }, 1000);
    return () => window.clearInterval(id);
  }, [sendState]);

  const keptCaptures = useMemo(() => {
    if (!session) return [];
    return session.captures.filter((c) => !removedCaptureIds.has(c.id));
  }, [session, removedCaptureIds]);

  const keptCustomEvents = useMemo(
    () => filterRemovedCaptureEvents(customEvents, removedCaptureIds),
    [customEvents, removedCaptureIds],
  );

  const keptSession = useMemo(() => {
    if (!session) return null;
    return { ...session, captures: keptCaptures };
  }, [session, keptCaptures]);

  const phaseGroups = useMemo(() => {
    if (!session) return [];
    return session.phases.map((p, i) => {
      const captures = keptCaptures.filter((c) => c.phaseId === p.id);
      return {
        phase: p,
        index: i + 1,
        captures,
      };
    });
  }, [session, keptCaptures]);

  const activeGroup = useMemo(() => {
    if (!active) return null;
    return phaseGroups.find((g) => g.phase.id === active.phaseId) ?? null;
  }, [active, phaseGroups]);

  const activeCapture: CaptureMarker | null = useMemo(() => {
    if (!active || !activeGroup) return null;
    return activeGroup.captures[active.captureIndex] ?? null;
  }, [active, activeGroup]);

  // Recompute visible button names whenever the session, kept captures, or masks change.
  useEffect(() => {
    if (!keptSession) {
      setAvailableLabels([]);
      return;
    }
    let cancelled = false;
    void computeVisibleLabelsMultiStreamInBrowser(
      keptSession,
      streams,
      captureMetaById,
      redactions,
      keptCustomEvents,
    )
      .then((labels) => {
        if (!cancelled) setAvailableLabels(labels);
      })
      .catch(() => {
        if (!cancelled) setAvailableLabels([]);
      });
    return () => {
      cancelled = true;
    };
  }, [keptSession, streams, captureMetaById, redactions, keptCustomEvents]);

  const handleRemoveCapture = useCallback(
    (captureId: string) => {
      setRemovedCaptureIds((prev) => {
        const next = new Set(prev);
        next.add(captureId);
        if (sessionIdParam) {
          void saveRemovedCaptureIds(sessionIdParam, next).catch(() => undefined);
        }
        return next;
      });
      setActive((prev) => {
        if (!prev) return null;
        return null;
      });
    },
    [sessionIdParam],
  );

  const visibleLabels = useMemo(
    () => availableLabels.filter((label) => !removedLabels.has(label)),
    [availableLabels, removedLabels],
  );

  const handleRemoveLabel = useCallback((label: string) => {
    setRemovedLabels((prev) => {
      const next = new Set(prev);
      next.add(label);
      return next;
    });
  }, []);

  const totalMasks = useMemo(() => {
    const keptIds = new Set(keptCaptures.map((c) => c.id));
    return Object.entries(redactions).reduce(
      (sum, [id, list]) =>
        keptIds.has(id)
          ? sum + list.filter((r) => r.w > 0 && r.h > 0).length
          : sum,
      0,
    );
  }, [keptCaptures, redactions]);

  const isBusy = cleaning || sendState.phase === "sending";
  const isSent = Boolean(sentSnapshot) || sendState.phase === "sent";
  const isFailed = !isSent && sendState.phase === "failed";

  const openInspector = useCallback(
    (phaseId: string, phaseIndex: number, phaseTitle: string, captureIndex: number) => {
      setInspectorMode("editing");
      setActive({ phaseId, phaseIndex, phaseTitle, captureIndex });
    },
    [],
  );

  const closeInspector = useCallback(() => {
    setActive(null);
    setInspectorMode("editing");
  }, []);

  const handleSaveMasks = useCallback(
    (regions: CensorRegion[]) => {
      if (!activeCapture) return;
      const valid = regions.filter((r) => r.w > 0 && r.h > 0);
      setRedactions((prev) => ({
        ...prev,
        [activeCapture.id]: valid,
      }));
      setActive(null);
      setInspectorMode("editing");
    },
    [activeCapture],
  );

  const cleanAndSend = useCallback(async () => {
    if (!session || isBusy) return;
    setCleanError(null);
    setDownloadMessage(null);
    setDownloadError(null);
    setCleaning(true);

    const trimmedName = workflowName.trim() || session.workflowName;
    const sessionToClean: RecordedSession = {
      ...session,
      workflowName: trimmedName,
      captures: keptCaptures,
    };

    let cleaned: RecordedSession;
    try {
      cleaned = await cleanMultiStreamSessionInBrowser(
        sessionToClean,
        streams,
        captureMetaById,
        redactions,
        {
          taskDescription,
          reviewedAt: Date.now(),
          removedLabels,
          customEvents: keptCustomEvents,
        },
      );
      const jsonSize = new Blob([JSON.stringify(cleaned)]).size;
      if (jsonSize > MAX_UPLOAD_JSON_BYTES) {
        if (mountedRef.current) {
          setCleaning(false);
          setCleanError(
            "This recording is too large to send (over 32 MB). Try removing some screenshots and send again.",
          );
        }
        return;
      }
      await chrome.storage.local.set({ [CLEANED_SESSION_STORAGE_KEY]: cleaned });
    } catch (e) {
      console.warn("[TeachOnce] Could not prepare recording:", errorMessage(e));
      if (mountedRef.current) {
        setCleaning(false);
        setCleanError(
          "We could not prepare your recording. Nothing was sent. Please try again.",
        );
      }
      return;
    }

    if (!mountedRef.current) return;
    setCleaning(false);
    setSendState({ phase: "sending", sessionId: session.id, startedAt: Date.now() });

    let timer: number | undefined;
    try {
      const response = await Promise.race([
        chrome.runtime.sendMessage({
          type: "TEACHONCE_UPLOAD_SESSION",
          sessionId: session.id,
        } satisfies ExtensionMessage) as Promise<SendState | undefined>,
        new Promise<never>((_, reject) => {
          timer = window.setTimeout(
            () => reject(new Error("Upload timed out waiting for the background worker.")),
            SEND_GUARD_TIMEOUT_MS,
          );
        }),
      ]);

      if (!mountedRef.current) return;
      if (response && matchesSession(response, session.id)) {
        setSendState(response);
        if (response.phase === "sent") {
          setSentSnapshot({
            handoffUrl: response.handoffUrl,
          });
        }
      } else {
        setSendState({
          phase: "failed",
          sessionId: session.id,
          error: SEND_UNCONFIRMED_MESSAGE,
        });
      }
    } catch (e) {
      console.warn("[TeachOnce] Send request failed:", errorMessage(e));
      if (!mountedRef.current) return;
      setSendState({
        phase: "failed",
        sessionId: session.id,
        reason: "timeout",
        error: SEND_UNCONFIRMED_MESSAGE,
      });
    } finally {
      if (timer !== undefined) window.clearTimeout(timer);
    }
  }, [session, keptCaptures, isBusy, redactions, workflowName, taskDescription, removedLabels, streams, captureMetaById, keptCustomEvents]);

  const handleDownloadCleaned = useCallback(async () => {
    setDownloadError(null);
    setDownloadMessage(null);
    try {
      const res = (await chrome.runtime.sendMessage({
        type: "TEACHONCE_DOWNLOAD_CLEANED",
        filename: session ? `teachonce-recording-${session.id}.json` : undefined,
      })) as { ok?: boolean; filename?: string; error?: string } | undefined;
      if (!res?.ok) {
        setDownloadError(res?.error ?? "Could not download the file.");
        return;
      }
      setDownloadMessage(
        `Saved ${res.filename ?? "file"} to your computer. This recording has not been sent.`,
      );
    } catch (e) {
      console.warn("[TeachOnce] Download failed:", errorMessage(e));
      setDownloadError("Could not download the file. Please try again.");
    }
  }, [session]);

  const handleDiscard = useCallback(async () => {
    if (isBusy || !session) return;
    const confirmed = window.confirm(
      "Discard this recording? It will be permanently deleted from your browser.",
    );
    if (!confirmed) return;
    try {
      const res = (await chrome.runtime.sendMessage({
        type: "TEACHONCE_DISCARD_RECORDING",
        sessionId: session.id,
      } satisfies ExtensionMessage)) as { ok?: boolean; error?: string } | undefined;
      if (!res?.ok) {
        setCleanError(
          res?.error ?? "Could not discard the recording. Please try again.",
        );
        return;
      }
      setSession(null);
      setDiscarded(true);
      setLoadStatus("empty");
    } catch (e) {
      console.warn("[TeachOnce] Discard failed:", errorMessage(e));
      setCleanError("Could not discard the recording. Please try again.");
    }
  }, [isBusy, session]);

  const openLibrary = useCallback(() => {
    const url =
      sentSnapshot?.handoffUrl ??
      (sendState.phase === "sent"
        ? sendState.handoffUrl
        : `${DASHBOARD_URL.replace(/\/+$/, "")}/library`);
    void chrome.tabs.create({ url });
  }, [sentSnapshot, sendState]);

  if (loadStatus === "loading") {
    return (
      <div className={styles.page}>
        <div className={styles.emptyCard} role="status">
          <h1 className={styles.emptyTitle}>Loading recording…</h1>
          <p className={styles.emptyText}>Nothing has been sent yet.</p>
        </div>
      </div>
    );
  }

  if (loadStatus === "empty" || !session) {
    return (
      <div className={styles.page}>
        <div className={styles.emptyCard}>
          <StatusPill tone="neutral">
            {discarded ? "Recording discarded" : "No recording loaded"}
          </StatusPill>
          <h1 className={styles.emptyTitle}>
            {discarded ? "Recording deleted" : "Nothing to review"}
          </h1>
          <p className={styles.emptyText}>
            {discarded
              ? "Your recording and screenshots were deleted from this browser. Nothing was sent."
              : cleanError ??
                "This review page did not find a matching recording in extension storage. Record a task in TeachOnce and open Review from the side panel."}
          </p>
          <div className={styles.emptyActions}>
            <Button variant="primary" onClick={openLibrary}>
              Open Workflow Library
            </Button>
          </div>
        </div>
      </div>
    );
  }

  if (isSent) {
    return (
      <div className={styles.page}>
        <div className={styles.card}>
          <div className={styles.statusRow}>
            <StatusPill tone="success">Sent</StatusPill>
          </div>
          <h1 className={styles.title}>{workflowName.trim() || session.workflowName}</h1>
          <p className={styles.subtitle}>
            Your recording was sent to TeachOnce. The copy in this browser was deleted.
          </p>
          <div className={styles.footerActions}>
            <Button variant="primary" onClick={openLibrary}>
              Open TeachOnce
            </Button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerTop}>
          <span className={styles.brand}>TeachOnce · Review before send</span>
          <StatusPill tone={isFailed ? "stopped" : isBusy ? "warning" : "neutral"}>
            {isBusy
              ? cleaning
                ? "Cleaning…"
                : "Sending…"
              : isFailed
                ? "Send failed"
                : "Not sent"}
          </StatusPill>
        </div>
        <h1 className={styles.title}>{workflowName.trim() || session.workflowName}</h1>
        <p className={styles.progressLine} aria-label="Progress">
          <span className={styles.progressDone}>1 Record (done)</span>
          <span aria-hidden="true"> · </span>
          <strong className={styles.progressCurrent}>2 Check</strong>
          <span aria-hidden="true"> · </span>
          <span>3 Send</span>
        </p>
        <p className={styles.subtitle}>
          <strong>Nothing has been sent yet.</strong> Check your screenshots and
          cover anything private before sending.
        </p>
      </header>

      <section className={styles.section} aria-labelledby="desc-heading">
        <h2 id="desc-heading" className={styles.sectionTitle}>
          Task details
        </h2>
        <div className={styles.fieldGroup}>
          <label htmlFor="workflow-name" className={styles.fieldLabel}>
            Task name
          </label>
          <input
            id="workflow-name"
            type="text"
            className={styles.nameInput}
            placeholder="Name this task"
            value={workflowName}
            onChange={(e) => setWorkflowName(e.target.value)}
            disabled={isBusy}
          />
        </div>
        <TextAreaField
          label="What should TeachOnce automate? (optional)"
          hint="Optional notes to accompany your cleaned recording."
          placeholder="e.g. Copy new invoice emails into the monthly tracking sheet."
          value={taskDescription}
          maxLength={MAX_TASK_DESCRIPTION_LENGTH}
          onChange={(e) => setTaskDescription(e.target.value)}
          disabled={isBusy}
        />
      </section>

      <section className={styles.section} aria-labelledby="captures-heading">
        <div className={styles.sectionHead}>
          <h2 id="captures-heading" className={styles.sectionTitle}>
            Steps &amp; screenshots
          </h2>
          <span className={styles.meta}>
            {plural(session.phases.length, "step")} ·{" "}
            {plural(keptCaptures.length, "screenshot")}
            {totalMasks > 0 ? ` · ${plural(totalMasks, "redaction mask")}` : ""}
          </span>
        </div>

        {keptCaptures.length === 0 && (
          <p className={styles.noCapturesBanner}>
            No screenshots for this recording. Screenshots are captured automatically while you record (and skipped on password screens), or when you click Screenshot. You can still send without them.
          </p>
        )}

        <ol className={styles.phaseList}>
          {phaseGroups.map(({ phase, index, captures }) => (
            <li key={phase.id} className={styles.phaseCard}>
              <div className={styles.phaseHead}>
                <span className={styles.phaseIndex}>{index}</span>
                <span className={styles.phaseTitle}>{phase.title}</span>
                <span className={styles.meta}>{plural(captures.length, "image")}</span>
              </div>

              {captures.length > 0 && (
                <div className={styles.thumbGrid}>
                  {captures.map((cap, ci) => {
                    const capRegions = (redactions[cap.id] ?? []).filter(
                      (r) => r.w > 0 && r.h > 0,
                    );
                    const count = capRegions.length;
                    return (
                      <div key={cap.id} className={styles.thumbItem}>
                        <div className={styles.thumbFrame}>
                          <EvidenceThumbnail
                            src={cap.thumb}
                            redacted={count > 0}
                            regions={capRegions}
                            label={`Step ${index} · ${phase.title}, image ${ci + 1}${
                              count > 0 ? ` (${plural(count, "mask")} applied)` : ""
                            }`}
                            onClick={() =>
                              openInspector(phase.id, index, phase.title, ci)
                            }
                          />
                        </div>
                        <div className={styles.thumbMeta}>
                          <span className={styles.thumbCaption}>
                            Image {ci + 1}
                            {count > 0 ? ` · ${plural(count, "mask")}` : " · Click to censor"}
                          </span>
                          <button
                            type="button"
                            className={styles.thumbRemove}
                            aria-label={`Remove image ${ci + 1} from step ${index}`}
                            disabled={isBusy}
                            onClick={() => handleRemoveCapture(cap.id)}
                          >
                            Remove
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </li>
          ))}
        </ol>
      </section>

      <section className={styles.section}>
        <p className={styles.alsoSent}>
          Also sent: what you clicked and typed into (not what you typed) and in
          what order, the website addresses, your task name and note. Text on
          the pages is removed from the recording, but it can still be seen in
          screenshots.
        </p>
        {visibleLabels.length > 0 && (
          <details className={styles.details}>
            <summary className={styles.detailsSummary}>
              Button names ({visibleLabels.length}) — remove any you don&apos;t want sent
            </summary>
            <div className={styles.detailsBody}>
              <ul className={styles.labelList}>
                {visibleLabels.map((label) => (
                  <li key={label} className={styles.labelChip}>
                    <span className={styles.labelText}>{label}</span>
                    <button
                      type="button"
                      className={styles.labelRemove}
                      aria-label={`Remove ${label}`}
                      disabled={isBusy}
                      onClick={() => handleRemoveLabel(label)}
                    >
                      Remove
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          </details>
        )}
      </section>

      {cleanError && (
        <div className={styles.errorBanner} role="alert">
          <strong>Could not clean recording.</strong> {cleanError}
        </div>
      )}

      {isFailed && sendState.phase === "failed" && (
        <div className={styles.errorBanner} role="alert">
          <strong>Could not send.</strong> {sendState.error}
        </div>
      )}

      {downloadError && (
        <div className={styles.errorBanner} role="alert">
          <strong>Download failed.</strong> {downloadError}
        </div>
      )}

      {downloadMessage && (
        <div className={styles.infoBanner} role="status">
          {downloadMessage}
        </div>
      )}

      <footer className={styles.footer}>
        <button
          type="button"
          className={styles.deleteLink}
          disabled={isBusy}
          onClick={() => void handleDiscard()}
        >
          Delete recording
        </button>
        <div className={styles.footerActions}>
          <p className={styles.consent}>
            TeachOnce and its AI will receive the cleaned recording.
          </p>
          {isFailed && (
            <Button
              variant="secondary"
              disabled={isBusy}
              onClick={() => void handleDownloadCleaned()}
            >
              Download file
            </Button>
          )}
          <Button
            variant="primary"
            disabled={isBusy}
            onClick={() => void cleanAndSend()}
          >
            {cleaning
              ? "Cleaning…"
              : sendState.phase === "sending"
                ? "Sending…"
                : isFailed
                  ? "Try again"
                  : "Send to TeachOnce"}
          </Button>
        </div>
      </footer>

      {active && activeGroup && activeCapture && (
        <EvidenceInspector
          key={activeCapture.id}
          captureId={activeCapture.id}
          src={activeCapture.thumb}
          context={`Step ${active.phaseIndex} · ${active.phaseTitle}`}
          index={active.captureIndex + 1}
          total={activeGroup.captures.length}
          regions={redactions[activeCapture.id] ?? []}
          mode={inspectorMode}
          onModeChange={setInspectorMode}
          onPrev={
            active.captureIndex > 0
              ? () => {
                  setInspectorMode("editing");
                  setActive({ ...active, captureIndex: active.captureIndex - 1 });
                }
              : undefined
          }
          onNext={
            active.captureIndex < activeGroup.captures.length - 1
              ? () => {
                  setInspectorMode("editing");
                  setActive({ ...active, captureIndex: active.captureIndex + 1 });
                }
              : undefined
          }
          onCancel={closeInspector}
          onClose={closeInspector}
          onSave={handleSaveMasks}
        />
      )}
    </div>
  );
}
