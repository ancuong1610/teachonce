import { useCallback, useEffect, useMemo, useState } from "react";

import {
  EvidenceInspector,
  type CaptureMarker,
  type CensorRegion,
  type InspectorMode,
  type RecordedSession,
} from "@teachonce/shared";

import { ACTIVE_LAYER_SESSION_KEY, removedCapturesStorageKey } from "../config";
import { loadRawRecording } from "../recordingDb";
import { loadRemovedCaptureIds } from "../sidepanel/removedCaptures";
import {
  loadReviewDraft,
  saveCaptureRedactions,
} from "../sidepanel/reviewDraft";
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
  const [removedIds, setRemovedIds] = useState<Set<string>>(() => new Set());
  const [redactions, setRedactions] = useState<Record<string, CensorRegion[]>>({});
  const [activeCaptureId, setActiveCaptureId] = useState<string | null>(null);
  const [mode, setMode] = useState<InspectorMode>("editing");

  const closeLayer = useCallback(async () => {
    await removeAllReviewLayers().catch(() => undefined);
    if (isTabMode()) {
      try {
        window.close();
      } catch {
        /* ignore */
      }
    }
  }, []);

  useEffect(() => {
    if (!token) {
      setAuthorized(false);
      return;
    }

    let cancelled = false;

    void (async () => {
      try {
        const store = await chrome.storage.session?.get(ACTIVE_LAYER_SESSION_KEY);
        const record = store?.[ACTIVE_LAYER_SESSION_KEY] as
          | ActiveLayerRecord
          | undefined;
        if (!record || record.token !== token) {
          if (!cancelled) setAuthorized(false);
          return;
        }

        const [loaded, persistedRemoved, draft] = await Promise.all([
          loadRawRecording(record.sessionId),
          loadRemovedCaptureIds(record.sessionId),
          loadReviewDraft(record.sessionId),
        ]);
        if (cancelled) return;
        if (!loaded || loaded.session.id !== record.sessionId) {
          setAuthorized(false);
          return;
        }

        setSession(loaded.session);
        setRemovedIds(persistedRemoved);
        setRedactions(draft.redactions);
        setActiveCaptureId(record.captureId);
        setMode("editing");
        setAuthorized(true);
      } catch {
        if (!cancelled) setAuthorized(false);
      }
    })();

    const onSessionChange = (
      changes: Record<string, chrome.storage.StorageChange>,
      area: string,
    ) => {
      if (area === "session" && changes[ACTIVE_LAYER_SESSION_KEY]) {
        const next = changes[ACTIVE_LAYER_SESSION_KEY].newValue as
          | ActiveLayerRecord
          | undefined;
        if (!next || next.token !== token) {
          setAuthorized(false);
          return;
        }
        setActiveCaptureId(next.captureId);
        setMode("editing");
      }
      if (area === "local" && session?.id) {
        const removedKey = removedCapturesStorageKey(session.id);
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

    chrome.storage.onChanged.addListener(onSessionChange);
    return () => {
      cancelled = true;
      chrome.storage.onChanged.removeListener(onSessionChange);
    };
  }, [token, session?.id]);

  const keptCaptures: CaptureMarker[] = useMemo(() => {
    if (!session) return [];
    return session.captures.filter((c) => !removedIds.has(c.id));
  }, [session, removedIds]);

  const activeCapture = useMemo(
    () => keptCaptures.find((c) => c.id === activeCaptureId) ?? null,
    [keptCaptures, activeCaptureId],
  );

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

  const handleSave = useCallback(
    async (regions: CensorRegion[]) => {
      if (session && activeCapture) {
        await saveCaptureRedactions(session.id, activeCapture.id, regions).catch(
          () => undefined,
        );
        const valid = regions.filter((r) => r.w > 0 && r.h > 0);
        setRedactions((prev) => ({
          ...prev,
          [activeCapture.id]: valid,
        }));
      }
      await closeLayer();
    },
    [session, activeCapture, closeLayer],
  );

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
      onModeChange={setMode}
      onPrev={
        phaseMeta.captureIndex > 0
          ? () => {
              setMode("editing");
              setActiveCaptureId(
                phaseMeta.phaseCaptures[phaseMeta.captureIndex - 1].id,
              );
            }
          : undefined
      }
      onNext={
        phaseMeta.captureIndex < phaseMeta.phaseCaptures.length - 1
          ? () => {
              setMode("editing");
              setActiveCaptureId(
                phaseMeta.phaseCaptures[phaseMeta.captureIndex + 1].id,
              );
            }
          : undefined
      }
      onCancel={() => void closeLayer()}
      onClose={() => void closeLayer()}
      onSave={(regions) => void handleSave(regions)}
    />
  );
}
