import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  EvidenceInspector,
  type CaptureMarker,
  type CensorRegion,
  type InspectorMode,
  type PhaseMarker,
  type RecordedSession,
} from "@teachonce/shared";

import { ACTIVE_LAYER_SESSION_KEY, removedCapturesStorageKey } from "../config";
import { loadRawRecording } from "../recordingDb";
import { loadRemovedCaptureIds } from "../sidepanel/removedCaptures";
import {
  loadReviewDraft,
  saveCaptureCaption,
  saveCaptureRedactions,
} from "../sidepanel/reviewDraft";
import { assignSteps } from "../sidepanel/reviewSteps";
import { removeAllReviewLayers, type ActiveLayerRecord } from "./controller";

function isTabMode(): boolean {
  return (
    new URLSearchParams(window.location.search).get("mode") === "tab" ||
    window.top === window
  );
}

export function LayerPage() {
  const token = useMemo(
    () => new URLSearchParams(window.location.search).get("token") ?? "",
    [],
  );

  const [authorized, setAuthorized] = useState(false);
  const [session, setSession] = useState<RecordedSession | null>(null);
  const [captions, setCaptions] = useState<Record<string, string>>({});
  const [removedIds, setRemovedIds] = useState<Set<string>>(() => new Set());
  const [redactions, setRedactions] = useState<Record<string, CensorRegion[]>>({});
  const [activeCaptureId, setActiveCaptureId] = useState<string | null>(null);
  const [mode, setMode] = useState<InspectorMode>("editing");
  const sessionIdRef = useRef<string | null>(null);
  /* The description as it was before typing, so Cancel can put it back. */
  const captionBeforeRef = useRef<Record<string, string>>({});
  /* Boxes are saved as they are drawn; these are what Cancel puts back. */
  const regionsBeforeRef = useRef<Record<string, CensorRegion[]>>({});
  const initializedRef = useRef(false);
  const closingRef = useRef(false);

  const closeLayer = useCallback(async () => {
    if (closingRef.current) return;
    closingRef.current = true;
    await removeAllReviewLayers().catch(() => undefined);
    if (isTabMode()) {
      try {
        window.close();
      } catch {
        /* ignore */
      }
    }
  }, []);

  // Initialize once per token: validate token, consume (delete) it from
  // chrome.storage.session so it is single-use, and load the recording.
  useEffect(() => {
    if (initializedRef.current) return;
    initializedRef.current = true;

    if (!token) {
      void closeLayer();
      return;
    }

    let cancelled = false;

    void (async () => {
      try {
        const store = await chrome.storage.session?.get(ACTIVE_LAYER_SESSION_KEY);
        const record = store?.[ACTIVE_LAYER_SESSION_KEY] as
          | ActiveLayerRecord
          | undefined;
        if (!record || !record.token || record.token !== token) {
          if (!cancelled) await closeLayer();
          return;
        }

        // Single-use token: delete token from chrome.storage.session right after
        // the first successful validation while keeping the active-layer record
        // so sending remains blocked until the layer is saved or closed.
        const { token: _consumedToken, ...recordWithoutToken } = record;
        void _consumedToken;
        await chrome.storage.session?.set({
          [ACTIVE_LAYER_SESSION_KEY]: recordWithoutToken,
        });

        const [loaded, persistedRemoved, draft] = await Promise.all([
          loadRawRecording(record.sessionId),
          loadRemovedCaptureIds(record.sessionId),
          loadReviewDraft(record.sessionId),
        ]);
        if (cancelled) return;
        if (!loaded || loaded.session.id !== record.sessionId) {
          setAuthorized(false);
          await closeLayer();
          return;
        }

        const existsAndKept = loaded.session.captures.some(
          (c) => c.id === record.captureId && !persistedRemoved.has(c.id),
        );
        if (!existsAndKept) {
          setAuthorized(false);
          await closeLayer();
          return;
        }

        sessionIdRef.current = loaded.session.id;
        const steps: PhaseMarker[] | undefined = draft.steps;
        setSession(
          steps
            ? {
                ...loaded.session,
                phases: steps,
                captures: assignSteps(loaded.session.captures, steps, draft.moved),
              }
            : loaded.session,
        );
        setCaptions(draft.captions ?? {});
        setRemovedIds(persistedRemoved);
        setRedactions(draft.redactions);
        setActiveCaptureId(record.captureId);
        setMode("editing");
        setAuthorized(true);
      } catch {
        if (!cancelled) await closeLayer();
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [token, closeLayer]);

  // Listen for storage updates without reloading/resetting the loaded layer.
  useEffect(() => {
    const onChange = (
      changes: Record<string, chrome.storage.StorageChange>,
      area: string,
    ) => {
      if (area === "session" && changes[ACTIVE_LAYER_SESSION_KEY]) {
        const next = changes[ACTIVE_LAYER_SESSION_KEY].newValue as
          | ActiveLayerRecord
          | undefined;
        const loadedSessionId = sessionIdRef.current;
        if (!loadedSessionId) return;
        if (!next || next.sessionId !== loadedSessionId) {
          setAuthorized(false);
          void closeLayer();
        }
        return;
      }
      if (area === "local" && sessionIdRef.current) {
        const removedKey = removedCapturesStorageKey(sessionIdRef.current);
        if (changes[removedKey]) {
          const raw = changes[removedKey].newValue;
          setRemovedIds(
            Array.isArray(raw)
              ? new Set(
                  raw.filter(
                    (x): x is string => typeof x === "string" && x.length > 0,
                  ),
                )
              : new Set(),
          );
        }
      }
    };

    chrome.storage.onChanged.addListener(onChange);
    return () => {
      chrome.storage.onChanged.removeListener(onChange);
    };
  }, [closeLayer]);

  const keptCaptures: CaptureMarker[] = useMemo(() => {
    if (!session) return [];
    return session.captures.filter((c) => !removedIds.has(c.id));
  }, [session, removedIds]);

  const activeCapture = useMemo(
    () => keptCaptures.find((c) => c.id === activeCaptureId) ?? null,
    [keptCaptures, activeCaptureId],
  );

  // If the screenshot currently open is removed, close the layer immediately
  // instead of rendering null while leaving an invisible iframe on top of the page.
  useEffect(() => {
    if (authorized && session && !activeCapture) {
      void closeLayer();
    }
  }, [authorized, session, activeCapture, closeLayer]);

  const phaseMeta = useMemo(() => {
    if (!session || !activeCapture) return null;
    const phaseIdx = session.phases.findIndex((p) => p.id === activeCapture.phaseId);
    const phase = phaseIdx >= 0 ? session.phases[phaseIdx] : null;
    const phaseCaptures = keptCaptures.filter(
      (c) => c.phaseId === activeCapture.phaseId,
    );
    const capIdx = phaseCaptures.findIndex((c) => c.id === activeCapture.id);
    return {
      context: phase ? `Step ${phaseIdx + 1} · ${phase.title}` : "Screenshot",
      phaseCaptures,
      captureIndex: Math.max(0, capIdx),
    };
  }, [session, activeCapture, keptCaptures]);

  /** Store this picture's boxes and description; false (and say so) if that failed. */
  const persist = async (regions?: CensorRegion[]): Promise<boolean> => {
    if (!session || !activeCapture) return true;
    const id = activeCapture.id;
    const boxes =
      regions ?? (id in regionsBeforeRef.current ? redactions[id] : undefined);
    try {
      if (boxes) await saveCaptureRedactions(session.id, id, boxes);
      if (id in captionBeforeRef.current) {
        await saveCaptureCaption(session.id, id, captions[id] ?? "");
      }
      return true;
    } catch {
      /* Stay open: leaving would let Send go out without this box. */
      window.alert("Could not save your changes to this picture. Please try again.");
      return false;
    }
  };

  const showCapture = async (captureId: string) => {
    if (!(await persist())) return;
    setMode("editing");
    setActiveCaptureId(captureId);
  };

  const discardAndClose = async () => {
    /* Every picture changed in this layer, not only the one on screen. */
    if (session) {
      try {
        for (const [captureId, before] of Object.entries(regionsBeforeRef.current)) {
          await saveCaptureRedactions(session.id, captureId, before);
        }
        for (const [captureId, before] of Object.entries(captionBeforeRef.current)) {
          await saveCaptureCaption(session.id, captureId, before);
        }
      } catch {
        window.alert("Could not undo your changes. Please press Cancel again.");
        return;
      }
    }
    await closeLayer();
  };

  if (!authorized || !session || !activeCapture || !phaseMeta) {
    return null;
  }

  return (
    <EvidenceInspector
      key={activeCapture.id}
      captureId={activeCapture.id}
      src={activeCapture.thumb}
      context={phaseMeta.context}
      index={phaseMeta.captureIndex + 1}
      total={phaseMeta.phaseCaptures.length}
      regions={redactions[activeCapture.id] ?? []}
      mode={mode}
      caption={captions[activeCapture.id] ?? ""}
      onCaptionChange={(text) => {
        captionBeforeRef.current[activeCapture.id] ??= captions[activeCapture.id] ?? "";
        setCaptions((prev) => ({ ...prev, [activeCapture.id]: text }));
        void saveCaptureCaption(session.id, activeCapture.id, text).catch(() =>
          window.alert("Could not save the description. Please type it again."),
        );
      }}
      onRegionsChange={(regions) => {
        const id = activeCapture.id;
        regionsBeforeRef.current[id] ??= redactions[id] ?? [];
        setRedactions((prev) => ({ ...prev, [id]: regions }));
        void saveCaptureRedactions(session.id, id, regions).catch(() =>
          window.alert("Could not save the boxes. Please press Save."),
        );
      }}
      onModeChange={setMode}
      onPrev={
        phaseMeta.captureIndex > 0
          ? () => void showCapture(phaseMeta.phaseCaptures[phaseMeta.captureIndex - 1].id)
          : undefined
      }
      onNext={
        phaseMeta.captureIndex < phaseMeta.phaseCaptures.length - 1
          ? () => void showCapture(phaseMeta.phaseCaptures[phaseMeta.captureIndex + 1].id)
          : undefined
      }
      onCancel={() => void discardAndClose()}
      onClose={() => void persist().then((ok) => { if (ok) void closeLayer(); })}
      onSave={(regions) => void persist(regions).then((ok) => { if (ok) void closeLayer(); })}
    />
  );
}
