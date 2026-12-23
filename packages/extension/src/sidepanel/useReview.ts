import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  cleanMultiStreamSessionInBrowser,
  computeVisibleLabelsByPhaseMultiStreamInBrowser,
  type CaptureFrameMetadata,
  type CensorRegion,
  type ExtensionMessage,
  type LabelsByPhase,
  type PhaseMarker,
  type RecordedSession,
  type RecordingStream,
  type SendState,
} from "@teachonce/shared";

import {
  CLEANED_SESSION_STORAGE_KEY,
  DASHBOARD_URL,
  SEND_STATE_STORAGE_KEY,
  removedCapturesStorageKey,
  reviewDraftStorageKey,
} from "../config";
import { isReviewLayerActiveForSession } from "../layer/controller";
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
import {
  loadReviewDraft,
  patchReviewDraft,
  renameDraftStep,
  type ReviewDraft,
} from "./reviewDraft";
import {
  addStep,
  assignSteps,
  dropActions,
  eventsForSteps,
  moveShot,
  remapMoved,
  type Moved,
  originsWithActions,
  removeStep,
  stepRange,
  stepsWithActions,
  type TimeRange,
} from "./reviewSteps";

export type ReviewLoadStatus = "idle" | "loading" | "ready" | "empty";

export const SEND_GUARD_TIMEOUT_MS = UPLOAD_TIMEOUT_MS + 5_000;

export function matchesSession(state: SendState | undefined, sessionId: string): boolean {
  if (!state) return false;
  if (state.phase === "idle") return true;
  if (state.phase === "sending" || state.phase === "sent") {
    return state.sessionId === sessionId;
  }
  return !state.sessionId || state.sessionId === sessionId;
}

/**
 * Shared helper for cleaning a session using the latest persisted review draft
 * and removed captures from `chrome.storage.local`. Exported so tests can
 * verify send always re-reads persisted redactions.
 */
export async function prepareCleanedSessionForSend(params: {
  session: RecordedSession;
  streams: RecordingStream[];
  captureMetaById: Record<string, CaptureFrameMetadata>;
  customEvents: unknown[];
  fallbackWorkflowName: string;
  fallbackTaskDescription: string;
  fallbackRemovedLabels: Iterable<string>;
  fallbackRemovedCaptureIds: ReadonlySet<string>;
  reviewedAt?: number;
  /** The steps on screen, in case the last step edit is not stored yet. */
  fallbackSteps?: PhaseMarker[];
  fallbackMoved?: Moved;
  fallbackDropped?: TimeRange[];
}): Promise<{ cleaned: RecordedSession; jsonBytes: number }> {
  const { session, streams, captureMetaById, customEvents } = params;
  const [persistedDraft, persistedRemoved] = await Promise.all([
    loadReviewDraft(session.id),
    loadRemovedCaptureIds(session.id),
  ]);

  const removedIds = new Set<string>([
    ...persistedRemoved,
    ...params.fallbackRemovedCaptureIds,
  ]);
  const steps = params.fallbackSteps ?? persistedDraft.steps;
  const captions = persistedDraft.captions ?? {};
  let keptCaptures = session.captures.filter((c) => !removedIds.has(c.id));
  let keptCustomEvents = filterRemovedCaptureEvents(customEvents, removedIds);
  if (steps) {
    const moved = params.fallbackMoved ?? persistedDraft.moved;
    keptCaptures = assignSteps(keptCaptures, steps, moved);
    keptCustomEvents = eventsForSteps(keptCustomEvents, steps, moved);
  }
  keptCaptures = keptCaptures.map((c) => {
    const caption = captions[c.id]?.trim();
    return caption ? { ...c, caption } : c;
  });

  const workflowName =
    (persistedDraft.workflowName ?? params.fallbackWorkflowName).trim() ||
    session.workflowName;
  const taskDescription =
    persistedDraft.taskDescription ?? params.fallbackTaskDescription;
  const removedLabels = [
    ...new Set([
      ...persistedDraft.removedLabels,
      ...params.fallbackRemovedLabels,
    ]),
  ];

  const ranges = [...(persistedDraft.dropped ?? []), ...(params.fallbackDropped ?? [])];
  const keptStreams = dropActions(streams, ranges);

  const sessionToClean: RecordedSession = {
    ...session,
    workflowName,
    /* The start page may belong to a deleted step. */
    href: ranges.length > 0 ? (originsWithActions(keptStreams)[0] ?? "") : session.href,
    phases: steps ?? session.phases,
    /* A screenshot taken at Stop can push a moved step 1 ms past the end. */
    endedAt: Math.max(session.endedAt, ...(steps ?? []).map((s) => s.at)),
    captures: keptCaptures,
  };

  const cleaned = await cleanMultiStreamSessionInBrowser(
    sessionToClean,
    keptStreams,
    captureMetaById,
    persistedDraft.redactions,
    {
      taskDescription,
      reviewedAt: params.reviewedAt ?? Date.now(),
      removedLabels,
      customEvents: keptCustomEvents,
    },
  );
  const jsonBytes = new Blob([JSON.stringify(cleaned)]).size;
  return { cleaned, jsonBytes };
}

export function useReview(sessionId: string | null, enabled: boolean) {
  const [loadStatus, setLoadStatus] = useState<ReviewLoadStatus>("idle");
  const [recorded, setSession] = useState<RecordedSession | null>(null);
  const [steps, setSteps] = useState<PhaseMarker[] | undefined>(undefined);
  const [moved, setMoved] = useState<Moved>({});
  const [dropped, setDropped] = useState<TimeRange[]>([]);
  const [streams, setStreams] = useState<RecordingStream[]>([]);
  const [captureMetaById, setCaptureMetaById] = useState<
    Record<string, CaptureFrameMetadata>
  >({});
  const [customEvents, setCustomEvents] = useState<unknown[]>([]);
  const [workflowName, setWorkflowNameState] = useState("");
  const [taskDescription, setTaskDescriptionState] = useState("");
  const [redactions, setRedactions] = useState<Record<string, CensorRegion[]>>({});
  const [removedCaptureIds, setRemovedCaptureIds] = useState<Set<string>>(
    () => new Set(),
  );
  const [removedLabels, setRemovedLabels] = useState<Set<string>>(() => new Set());
  const [availableLabelsByPhase, setAvailableLabelsByPhase] = useState<LabelsByPhase>({
    byPhaseId: {},
    otherLabels: [],
  });
  const [cleaning, setCleaning] = useState(false);
  const [cleanError, setCleanError] = useState<string | null>(null);
  const [downloadMessage, setDownloadMessage] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [discarded, setDiscarded] = useState(false);
  const [sendState, setSendState] = useState<SendState>(IDLE_SEND_STATE);
  const [sentSnapshot, setSentSnapshot] = useState<{ handoffUrl: string } | null>(null);
  const mountedRef = useRef(true);
  /* What the user sees: the recording with their step repairs applied. */
  const session = useMemo(
    () =>
      recorded && steps
        ? { ...recorded, phases: steps, captures: assignSteps(recorded.captures, steps, moved) }
        : recorded,
    [recorded, steps, moved],
  );

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!enabled || !sessionId) {
      setSession(null);
      setStreams([]);
      setCaptureMetaById({});
      setCustomEvents([]);
      setDownloadMessage(null);
      setDownloadError(null);
      setLoadStatus(enabled ? "empty" : "idle");
      return;
    }

    let cancelled = false;
    setLoadStatus("loading");
    setCleanError(null);
    setDownloadMessage(null);
    setDownloadError(null);
    setDiscarded(false);
    setSentSnapshot(null);

    void Promise.all([
      loadRawRecording(sessionId),
      chrome.storage.local.get(SEND_STATE_STORAGE_KEY),
      loadRemovedCaptureIds(sessionId),
      loadReviewDraft(sessionId),
    ])
      .then(([loaded, store, persistedRemoved, draft]) => {
        if (cancelled) return;
        const storedSend = store[SEND_STATE_STORAGE_KEY] as SendState | undefined;

        if (storedSend && matchesSession(storedSend, sessionId)) {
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

        if (!loaded || loaded.session.id !== sessionId) {
          setSession(null);
          setStreams([]);
          setCaptureMetaById({});
          setCustomEvents([]);
          setLoadStatus("empty");
          return;
        }

        setSession(loaded.session);
        setStreams(loaded.streams);
        setCaptureMetaById(loaded.captureMetaById);
        setCustomEvents(loaded.recording.customEvents ?? []);
        setRemovedCaptureIds(persistedRemoved);
        setRedactions(draft.redactions);
        setSteps(draft.steps);
        setMoved(draft.moved ?? {});
        setDropped(draft.dropped ?? []);
        setRemovedLabels(new Set(draft.removedLabels));
        setWorkflowNameState(draft.workflowName ?? loaded.session.workflowName);
        setTaskDescriptionState(
          draft.taskDescription ?? loaded.session.review?.taskDescription ?? "",
        );
        setLoadStatus("ready");
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setCleanError(
          `Could not read recording from extension storage: ${errorMessage(e)}`,
        );
        setLoadStatus("empty");
      });

    const draftKey = reviewDraftStorageKey(sessionId);
    const removedKey = removedCapturesStorageKey(sessionId);

    const onChange = (
      changes: Record<string, chrome.storage.StorageChange>,
      area: string,
    ) => {
      if (area !== "local") return;
      if (changes[SEND_STATE_STORAGE_KEY]) {
        const next =
          (changes[SEND_STATE_STORAGE_KEY].newValue as SendState | undefined) ??
          IDLE_SEND_STATE;
        if (matchesSession(next, sessionId)) {
          setSendState(next);
        }
      }
      if (changes[draftKey]) {
        const nextDraft = changes[draftKey].newValue as ReviewDraft | undefined;
        /* Keep the old value when unchanged: typing a caption must not
           re-inspect every screenshot. */
        const keep =
          <T,>(next: T) =>
          (prev: T) =>
            JSON.stringify(prev) === JSON.stringify(next) ? prev : next;
        setRedactions(keep(nextDraft?.redactions ?? {}));
        setSteps(keep(nextDraft?.steps));
        setMoved(keep(nextDraft?.moved ?? {}));
        /* A deletion is never undone, even by an older stored draft. */
        setDropped((prev) => {
          const added = (nextDraft?.dropped ?? []).filter(
            (r) => !prev.some((p) => p.from === r.from && p.to === r.to),
          );
          return added.length > 0 ? [...prev, ...added] : prev;
        });
        const labels = nextDraft?.removedLabels ?? [];
        setRemovedLabels((prev) =>
          labels.length === prev.size && labels.every((l) => prev.has(l))
            ? prev
            : new Set(labels),
        );
        if (typeof nextDraft?.workflowName === "string") {
          setWorkflowNameState(nextDraft.workflowName);
        }
        if (typeof nextDraft?.taskDescription === "string") {
          setTaskDescriptionState(nextDraft.taskDescription);
        }
      }
      if (changes[removedKey]) {
        const raw = changes[removedKey].newValue;
        setRemovedCaptureIds(
          Array.isArray(raw)
            ? new Set(raw.filter((x): x is string => typeof x === "string" && x.length > 0))
            : new Set(),
        );
      }
    };

    chrome.storage.onChanged.addListener(onChange);
    return () => {
      cancelled = true;
      chrome.storage.onChanged.removeListener(onChange);
    };
  }, [sessionId, enabled]);

  // Recover if a "sending" state becomes stale while the panel stays open.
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

  const setWorkflowName = useCallback(
    (value: string) => {
      setWorkflowNameState(value);
      if (sessionId) {
        void patchReviewDraft(sessionId, { workflowName: value }).catch(() => undefined);
      }
    },
    [sessionId],
  );

  const setTaskDescription = useCallback(
    (value: string) => {
      setTaskDescriptionState(value);
      if (sessionId) {
        void patchReviewDraft(sessionId, { taskDescription: value }).catch(
          () => undefined,
        );
      }
    },
    [sessionId],
  );

  const keptCaptures = useMemo(() => {
    if (!session) return [];
    return session.captures.filter((c) => !removedCaptureIds.has(c.id));
  }, [session, removedCaptureIds]);

  const keptCustomEvents = useMemo(() => {
    const kept = filterRemovedCaptureEvents(customEvents, removedCaptureIds);
    return steps ? eventsForSteps(kept, steps, moved) : kept;
  }, [customEvents, removedCaptureIds, steps, moved]);

  const keptSession = useMemo(() => {
    if (!session) return null;
    return { ...session, captures: keptCaptures };
  }, [session, keptCaptures]);

  const phaseGroups = useMemo(() => {
    if (!session) return [];
    return session.phases.map((p, i) => ({
      phase: p,
      index: i + 1,
      captures: keptCaptures.filter((c) => c.phaseId === p.id),
    }));
  }, [session, keptCaptures]);

  const keptStreams = useMemo(() => dropActions(streams, dropped), [streams, dropped]);
  /* A step is empty when it has neither a screenshot nor a click or typing. */
  const stepsWithContent = useMemo(() => {
    if (!session) return new Set<number>();
    const found = stepsWithActions(session.phases, keptStreams);
    for (const c of keptCaptures) {
      found.add(session.phases.findIndex((p) => p.id === c.phaseId));
    }
    return found;
  }, [session, keptStreams, keptCaptures]);

  // Recompute visible button names per step whenever the session, kept captures, or masks change.
  useEffect(() => {
    if (!keptSession) {
      setAvailableLabelsByPhase({ byPhaseId: {}, otherLabels: [] });
      return;
    }
    let cancelled = false;
    void computeVisibleLabelsByPhaseMultiStreamInBrowser(
      keptSession,
      keptStreams,
      captureMetaById,
      redactions,
      keptCustomEvents,
    )
      .then((res) => {
        if (!cancelled) setAvailableLabelsByPhase(res);
      })
      .catch(() => {
        if (!cancelled) setAvailableLabelsByPhase({ byPhaseId: {}, otherLabels: [] });
      });
    return () => {
      cancelled = true;
    };
  }, [keptSession, keptStreams, captureMetaById, redactions, keptCustomEvents]);

  const labelsByPhase = useMemo(() => {
    const byPhaseId: Record<string, string[]> = {};
    for (const [phaseId, list] of Object.entries(availableLabelsByPhase.byPhaseId)) {
      byPhaseId[phaseId] = list.filter((l) => !removedLabels.has(l));
    }
    const otherLabels = availableLabelsByPhase.otherLabels.filter(
      (l) => !removedLabels.has(l),
    );
    return { byPhaseId, otherLabels };
  }, [availableLabelsByPhase, removedLabels]);

  const handleRemoveCapture = useCallback(
    (captureId: string) => {
      setRemovedCaptureIds((prev) => {
        const next = new Set(prev);
        next.add(captureId);
        if (sessionId) {
          void saveRemovedCaptureIds(sessionId, next).catch(() => undefined);
        }
        return next;
      });
    },
    [sessionId],
  );

  const handleRemoveLabel = useCallback(
    (label: string) => {
      setRemovedLabels((prev) => {
        const next = new Set(prev);
        next.add(label);
        if (sessionId) {
          void patchReviewDraft(sessionId, { removedLabels: [...next] }).catch(
            () => undefined,
          );
        }
        return next;
      });
    },
    [sessionId],
  );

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

  const renamePhase = useCallback(
    async (phaseId: string, title: string) => {
      const trimmed = title.trim();
      if (!trimmed) return;
      setSession((prev) =>
        prev
          ? {
              ...prev,
              phases: prev.phases.map((p) =>
                p.id === phaseId ? { ...p, title: trimmed } : p,
              ),
            }
          : prev,
      );
      setSteps((prev) =>
        prev?.map((p) => (p.id === phaseId ? { ...p, title: trimmed } : p)),
      );
      if (sessionId) await renameDraftStep(sessionId, phaseId, trimmed).catch(() => undefined);
      try {
        await chrome.runtime.sendMessage({
          type: "TEACHONCE_RENAME_PHASE",
          id: phaseId,
          title: trimmed,
        } satisfies ExtensionMessage);
      } catch {
        /* ignore */
      }
    },
    [sessionId],
  );

  /** Save a repair to the steps: their start times, moved screenshots, or both. */
  const saveRepair = useCallback(
    (next: PhaseMarker[], nextMoved: Moved) => {
      if (!sessionId) return;
      setSteps(next);
      setMoved(nextMoved);
      void patchReviewDraft(sessionId, { steps: next, moved: nextMoved }).catch(() => {
        setSteps(steps);
        setMoved(moved);
        setCleanError("Could not save the step change. Please try again.");
      });
    },
    [sessionId, steps, moved],
  );

  const editSteps = useCallback(
    (edit: (current: PhaseMarker[]) => PhaseMarker[]) => {
      if (!session) return;
      const next = edit(session.phases);
      if (next !== session.phases) saveRepair(next, moved);
    },
    [session, moved, saveRepair],
  );

  const handleMoveCapture = useCallback(
    (captureId: string, target: number) => {
      if (!session) return;
      const next = moveShot(session.phases, keptCaptures, moved, captureId, target);
      if (next.steps !== session.phases || next.moved !== moved) {
        saveRepair(next.steps, next.moved);
      }
    },
    [session, keptCaptures, moved, saveRepair],
  );
  const handleAddStep = useCallback(
    (index: number) =>
      editSteps((s) => addStep(s, index, crypto.randomUUID(), session?.endedAt ?? 0)),
    [editSteps, session],
  );
  const handleRemoveStep = useCallback(
    (index: number) => {
      if (!session) return;
      const next = removeStep(session.phases, index);
      if (next !== session.phases) saveRepair(next, remapMoved(session.phases, moved, index));
    },
    [session, moved, saveRepair],
  );

  /** Delete a step together with its screenshots, clicks and typing. */
  const handleDeleteStepContents = useCallback(
    (index: number) => {
      if (!session || !sessionId || session.phases.length < 2) return;
      const phase = session.phases[index];
      if (!phase) return;
      const nextDropped = [...dropped, stepRange(session.phases, index)];
      const nextRemoved = new Set(removedCaptureIds);
      for (const c of keptCaptures) if (c.phaseId === phase.id) nextRemoved.add(c.id);
      const nextSteps = removeStep(session.phases, index);
      setDropped(nextDropped);
      setRemovedCaptureIds(nextRemoved);
      setSteps(nextSteps);
      void Promise.all([
        patchReviewDraft(sessionId, { steps: nextSteps, dropped: nextDropped }),
        saveRemovedCaptureIds(sessionId, nextRemoved),
      ]).catch(() =>
        /* Send still uses what is on screen, so nothing deleted goes out now. */
        setCleanError("Could not save the deletion. Please check before closing."),
      );
    },
    [session, sessionId, dropped, removedCaptureIds, keptCaptures],
  );

  const cleanAndSend = useCallback(async () => {
    if (!session || isBusy) return;
    setCleanError(null);
    setDownloadMessage(null);
    setDownloadError(null);

    if (await isReviewLayerActiveForSession(session.id)) {
      if (mountedRef.current) {
        setCleanError("Save or close the open picture first");
      }
      return;
    }

    setCleaning(true);

    let cleaned: RecordedSession;
    try {
      const prepared = await prepareCleanedSessionForSend({
        session: recorded ?? session,
        fallbackSteps: steps,
        fallbackMoved: moved,
        fallbackDropped: dropped,
        streams,
        captureMetaById,
        customEvents,
        fallbackWorkflowName: workflowName,
        fallbackTaskDescription: taskDescription,
        fallbackRemovedLabels: removedLabels,
        fallbackRemovedCaptureIds: removedCaptureIds,
      });
      if (prepared.jsonBytes > MAX_UPLOAD_JSON_BYTES) {
        if (mountedRef.current) {
          setCleaning(false);
          setCleanError(
            "This recording is too large to send (over 32 MB). Try removing some screenshots and send again.",
          );
        }
        return;
      }
      cleaned = prepared.cleaned;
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
          setSentSnapshot({ handoffUrl: response.handoffUrl });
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
  }, [
    session,
    recorded,
    steps,
    moved,
    dropped,
    isBusy,
    streams,
    captureMetaById,
    customEvents,
    workflowName,
    taskDescription,
    removedLabels,
    removedCaptureIds,
  ]);

  const handleDownloadCleaned = useCallback(async () => {
    setDownloadError(null);
    setDownloadMessage(null);
    try {
      /* Rebuild the file: the copy from a failed send may hold what was deleted since. */
      if (session) {
        const { cleaned } = await prepareCleanedSessionForSend({
          session: recorded ?? session,
          fallbackSteps: steps,
          fallbackMoved: moved,
          fallbackDropped: dropped,
          streams,
          captureMetaById,
          customEvents,
          fallbackWorkflowName: workflowName,
          fallbackTaskDescription: taskDescription,
          fallbackRemovedLabels: removedLabels,
          fallbackRemovedCaptureIds: removedCaptureIds,
        });
        await chrome.storage.local.set({ [CLEANED_SESSION_STORAGE_KEY]: cleaned });
      }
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
  }, [
    session,
    recorded,
    steps,
    moved,
    dropped,
    streams,
    captureMetaById,
    customEvents,
    workflowName,
    taskDescription,
    removedLabels,
    removedCaptureIds,
  ]);

  const handleDiscard = useCallback(async (): Promise<boolean> => {
    if (isBusy || !session) return false;
    const confirmed = window.confirm(
      "Discard this recording? It will be permanently deleted from your browser.",
    );
    if (!confirmed) return false;
    try {
      const res = (await chrome.runtime.sendMessage({
        type: "TEACHONCE_DISCARD_RECORDING",
        sessionId: session.id,
      } satisfies ExtensionMessage)) as { ok?: boolean; error?: string } | undefined;
      if (!res?.ok) {
        setCleanError(
          res?.error ?? "Could not discard the recording. Please try again.",
        );
        return false;
      }
      setSession(null);
      setDiscarded(true);
      setLoadStatus("empty");
      return true;
    } catch (e) {
      console.warn("[TeachOnce] Discard failed:", errorMessage(e));
      setCleanError("Could not discard the recording. Please try again.");
      return false;
    }
  }, [isBusy, session]);

  /* The library only: opening the hand-off link again would make a second draft. */
  const openLibrary = useCallback(() => {
    void chrome.tabs.create({ url: `${DASHBOARD_URL.replace(/\/+$/, "")}/library` });
  }, []);

  return {
    loadStatus,
    session,
    workflowName,
    setWorkflowName,
    taskDescription,
    setTaskDescription,
    redactions,
    keptCaptures,
    phaseGroups,
    labelsByPhase,
    totalMasks,
    cleaning,
    cleanError,
    downloadMessage,
    downloadError,
    discarded,
    sendState,
    sentSnapshot,
    isBusy,
    isSent,
    isFailed,
    handleRemoveCapture,
    handleRemoveLabel,
    renamePhase,
    handleMoveCapture,
    handleAddStep,
    handleRemoveStep,
    handleDeleteStepContents,
    stepsWithContent,
    /* Set once something was deleted: the recorder's site list is then too wide. */
    keptHosts:
      dropped.length > 0
        ? originsWithActions(keptStreams).map((o) => URL.parse(o)?.host ?? o)
        : undefined,
    cleanAndSend,
    handleDownloadCleaned,
    handleDiscard,
    openLibrary,
  };
}
