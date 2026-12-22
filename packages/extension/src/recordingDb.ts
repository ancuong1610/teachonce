import type {
  CaptureFrameMetadata,
  CaptureMarker,
  PhaseMarker,
  RecordedSession,
  RecorderPrivacyOptions,
  RecordingStream,
  RecordingStreamMeta,
} from "@teachonce/shared";

export const RECORDING_DB_NAME = "teachonce-recordings";
export const RECORDING_DB_VERSION = 1;

export const MAX_RECORDING_DURATION_MS = 60 * 60 * 1000; // 60 minutes
export const MAX_RECORDING_RAW_BYTES = 200 * 1024 * 1024; // 200 MB

export type BatchWarningKind = "gap" | "duplicate" | "out_of_order";

export interface BatchWarning {
  streamId: string;
  kind: BatchWarningKind;
  expectedSeq: number;
  receivedSeq: number;
  at: number;
}

export interface StoredRecording {
  id: string;
  version: "1.0";
  workflowName: string;
  href: string;
  status: "recording" | "stopped";
  startedAt: number;
  endedAt: number | null;
  phases: PhaseMarker[];
  customEvents: unknown[];
  rawBytes: number;
  eventCount: number;
  batchWarnings: BatchWarning[];
  stopReason?: "duration_limit" | "size_limit";
  privacy: RecorderPrivacyOptions;
}

export interface StoredStreamMeta extends RecordingStreamMeta {
  recordingId: string;
  lastSeq: number;
  expectedSeq: number;
  batchCount: number;
  eventCount: number;
  rawBytes: number;
}

export interface StoredBatch {
  recordingId: string;
  streamId: string;
  seq: number;
  events: unknown[];
  bytes: number;
}

export interface StoredCapture extends CaptureMarker {
  recordingId: string;
  meta: CaptureFrameMetadata;
}

export interface AppendBatchInput {
  recordingId: string;
  streamId: string;
  tabId: number;
  frameId: number;
  topOrigin: string;
  host: string;
  seq: number;
  events: unknown[];
  interacted: boolean;
  startedAt: number;
}

export interface AppendBatchResult {
  accepted: boolean;
  status: "ok" | "duplicate" | "gap" | "out_of_order" | "ignored";
  warning?: BatchWarning;
  rawBytes: number;
  eventCount: number;
  hosts: string[];
  hitSizeLimit: boolean;
  hitDurationLimit: boolean;
}

export interface LoadedRawRecording {
  recording: StoredRecording;
  session: RecordedSession;
  streams: RecordingStream[];
  captureMetaById: Record<string, CaptureFrameMetadata>;
  hosts: string[];
}

const STORE_RECORDINGS = "recordings";
const STORE_STREAMS = "streams";
const STORE_BATCHES = "batches";
const STORE_CAPTURES = "captures";

let dbPromise: Promise<IDBDatabase> | null = null;

function openDb(): Promise<IDBDatabase> {
  if (dbPromise) return dbPromise;
  dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
    const req = indexedDB.open(RECORDING_DB_NAME, RECORDING_DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_RECORDINGS)) {
        db.createObjectStore(STORE_RECORDINGS, { keyPath: "id" });
      }
      if (!db.objectStoreNames.contains(STORE_STREAMS)) {
        const s = db.createObjectStore(STORE_STREAMS, { keyPath: "streamId" });
        s.createIndex("by_recording", "recordingId", { unique: false });
      }
      if (!db.objectStoreNames.contains(STORE_BATCHES)) {
        const b = db.createObjectStore(STORE_BATCHES, { keyPath: ["streamId", "seq"] });
        b.createIndex("by_recording", "recordingId", { unique: false });
        b.createIndex("by_stream", "streamId", { unique: false });
      }
      if (!db.objectStoreNames.contains(STORE_CAPTURES)) {
        const c = db.createObjectStore(STORE_CAPTURES, { keyPath: "id" });
        c.createIndex("by_recording", "recordingId", { unique: false });
      }
    };
    req.onsuccess = () => {
      const db = req.result;
      db.onclose = () => {
        dbPromise = null;
      };
      resolve(db);
    };
    req.onerror = () => {
      dbPromise = null;
      reject(req.error ?? new Error("Failed to open IndexedDB."));
    };
  });
  return dbPromise;
}

function reqToPromise<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error ?? new Error("IndexedDB request failed."));
  });
}

function txDone(tx: IDBTransaction): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error ?? new Error("IndexedDB transaction failed."));
    tx.onabort = () => reject(tx.error ?? new Error("IndexedDB transaction aborted."));
  });
}

function deleteByRecordingIndex(store: IDBObjectStore, recordingId: string): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const idx = store.index("by_recording");
    const req = idx.openKeyCursor(IDBKeyRange.only(recordingId));
    req.onsuccess = () => {
      const cursor = req.result;
      if (!cursor) {
        resolve();
        return;
      }
      store.delete(cursor.primaryKey);
      cursor.continue();
    };
    req.onerror = () => reject(req.error ?? new Error("Cursor delete failed."));
  });
}

function uniqueSortedHosts(streams: Array<Pick<StoredStreamMeta, "host" | "interacted">>): string[] {
  const hosts = new Set<string>();
  for (const s of streams) {
    if (s.interacted && s.host) hosts.add(s.host);
  }
  return [...hosts].sort();
}

export async function createRecording(rec: StoredRecording): Promise<void> {
  const db = await openDb();
  const tx = db.transaction([STORE_RECORDINGS], "readwrite");
  tx.objectStore(STORE_RECORDINGS).put(rec);
  await txDone(tx);
}

export async function getRecording(id: string): Promise<StoredRecording | undefined> {
  const db = await openDb();
  const tx = db.transaction([STORE_RECORDINGS], "readonly");
  const result = await reqToPromise(tx.objectStore(STORE_RECORDINGS).get(id));
  await txDone(tx);
  return result as StoredRecording | undefined;
}

export async function updateRecording(
  id: string,
  updater: (rec: StoredRecording) => StoredRecording | void,
): Promise<StoredRecording | undefined> {
  const db = await openDb();
  const tx = db.transaction([STORE_RECORDINGS], "readwrite");
  const store = tx.objectStore(STORE_RECORDINGS);
  const existing = (await reqToPromise(store.get(id))) as StoredRecording | undefined;
  if (!existing) {
    await txDone(tx);
    return undefined;
  }
  const updated = updater(existing) ?? existing;
  store.put(updated);
  await txDone(tx);
  return updated;
}

export async function getActiveRecording(): Promise<StoredRecording | undefined> {
  const db = await openDb();
  const tx = db.transaction([STORE_RECORDINGS], "readonly");
  const all = (await reqToPromise(tx.objectStore(STORE_RECORDINGS).getAll())) as StoredRecording[];
  await txDone(tx);
  return all.find((r) => r.status === "recording");
}

export async function getLatestStoppedRecording(): Promise<StoredRecording | undefined> {
  const db = await openDb();
  const tx = db.transaction([STORE_RECORDINGS], "readonly");
  const all = (await reqToPromise(tx.objectStore(STORE_RECORDINGS).getAll())) as StoredRecording[];
  await txDone(tx);
  const stopped = all
    .filter((r) => r.status === "stopped")
    .sort((a, b) => (b.endedAt ?? b.startedAt) - (a.endedAt ?? a.startedAt));
  return stopped[0];
}

export async function listStreamMetas(recordingId: string): Promise<StoredStreamMeta[]> {
  const db = await openDb();
  const tx = db.transaction([STORE_STREAMS], "readonly");
  const idx = tx.objectStore(STORE_STREAMS).index("by_recording");
  const rows = (await reqToPromise(idx.getAll(IDBKeyRange.only(recordingId)))) as StoredStreamMeta[];
  await txDone(tx);
  return rows;
}

export async function appendStreamBatch(input: AppendBatchInput): Promise<AppendBatchResult> {
  const db = await openDb();
  const batchJsonBytes = new TextEncoder().encode(JSON.stringify(input.events)).byteLength;

  const tx = db.transaction([STORE_RECORDINGS, STORE_STREAMS, STORE_BATCHES], "readwrite");
  const recStore = tx.objectStore(STORE_RECORDINGS);
  const streamStore = tx.objectStore(STORE_STREAMS);
  const batchStore = tx.objectStore(STORE_BATCHES);

  const rec = (await reqToPromise(recStore.get(input.recordingId))) as StoredRecording | undefined;
  if (!rec || rec.status !== "recording") {
    await txDone(tx);
    return {
      accepted: false,
      status: "ignored",
      rawBytes: rec?.rawBytes ?? 0,
      eventCount: rec?.eventCount ?? 0,
      hosts: [],
      hitSizeLimit: false,
      hitDurationLimit: false,
    };
  }

  let meta = (await reqToPromise(streamStore.get(input.streamId))) as StoredStreamMeta | undefined;
  if (!meta) {
    meta = {
      recordingId: input.recordingId,
      streamId: input.streamId,
      tabId: input.tabId,
      frameId: input.frameId,
      topOrigin: input.topOrigin,
      host: input.host,
      interacted: input.interacted,
      startedAt: input.startedAt,
      lastSeq: -1,
      expectedSeq: 0,
      batchCount: 0,
      eventCount: 0,
      rawBytes: 0,
    };
  }

  const existingBatch = await reqToPromise(batchStore.get([input.streamId, input.seq]));
  let warning: BatchWarning | undefined;
  let status: AppendBatchResult["status"] = "ok";

  if (existingBatch !== undefined) {
    warning = {
      streamId: input.streamId,
      kind: "duplicate",
      expectedSeq: meta.expectedSeq,
      receivedSeq: input.seq,
      at: Date.now(),
    };
    rec.batchWarnings.push(warning);
    recStore.put(rec);
    const allStreams = (await reqToPromise(
      streamStore.index("by_recording").getAll(IDBKeyRange.only(input.recordingId)),
    )) as StoredStreamMeta[];
    await txDone(tx);
    return {
      accepted: false,
      status: "duplicate",
      warning,
      rawBytes: rec.rawBytes,
      eventCount: rec.eventCount,
      hosts: uniqueSortedHosts(allStreams),
      hitSizeLimit: rec.rawBytes >= MAX_RECORDING_RAW_BYTES,
      hitDurationLimit: Date.now() - rec.startedAt >= MAX_RECORDING_DURATION_MS,
    };
  }

  if (input.seq > meta.expectedSeq) {
    status = "gap";
    warning = {
      streamId: input.streamId,
      kind: "gap",
      expectedSeq: meta.expectedSeq,
      receivedSeq: input.seq,
      at: Date.now(),
    };
    rec.batchWarnings.push(warning);
  } else if (input.seq < meta.expectedSeq) {
    status = "out_of_order";
    warning = {
      streamId: input.streamId,
      kind: "out_of_order",
      expectedSeq: meta.expectedSeq,
      receivedSeq: input.seq,
      at: Date.now(),
    };
    rec.batchWarnings.push(warning);
  }

  const batch: StoredBatch = {
    recordingId: input.recordingId,
    streamId: input.streamId,
    seq: input.seq,
    events: input.events,
    bytes: batchJsonBytes,
  };
  batchStore.put(batch);

  meta.interacted = meta.interacted || input.interacted;
  if (!meta.topOrigin && input.topOrigin) {
    meta.topOrigin = input.topOrigin;
    meta.host = input.host;
  }
  meta.lastSeq = Math.max(meta.lastSeq, input.seq);
  meta.expectedSeq = Math.max(meta.expectedSeq, input.seq + 1);
  meta.batchCount += 1;
  meta.eventCount += input.events.length;
  meta.rawBytes += batchJsonBytes;
  streamStore.put(meta);

  rec.rawBytes += batchJsonBytes;
  rec.eventCount += input.events.length;
  recStore.put(rec);

  const allStreams = (await reqToPromise(
    streamStore.index("by_recording").getAll(IDBKeyRange.only(input.recordingId)),
  )) as StoredStreamMeta[];

  await txDone(tx);

  return {
    accepted: true,
    status,
    warning,
    rawBytes: rec.rawBytes,
    eventCount: rec.eventCount,
    hosts: uniqueSortedHosts(allStreams),
    hitSizeLimit: rec.rawBytes >= MAX_RECORDING_RAW_BYTES,
    hitDurationLimit: Date.now() - rec.startedAt >= MAX_RECORDING_DURATION_MS,
  };
}

/**
 * Deletes every stream whose user interaction flag is false, WITHOUT reading
 * any of its stored batches. Returns the remaining interacted host names.
 */
export async function pruneNonInteractedStreams(recordingId: string): Promise<string[]> {
  const db = await openDb();
  const tx = db.transaction([STORE_STREAMS, STORE_BATCHES], "readwrite");
  const streamStore = tx.objectStore(STORE_STREAMS);
  const batchStore = tx.objectStore(STORE_BATCHES);
  const rows = (await reqToPromise(
    streamStore.index("by_recording").getAll(IDBKeyRange.only(recordingId)),
  )) as StoredStreamMeta[];

  const kept: StoredStreamMeta[] = [];
  for (const row of rows) {
    if (row.interacted) {
      kept.push(row);
    } else {
      streamStore.delete(row.streamId);
      const range = IDBKeyRange.bound([row.streamId, 0], [row.streamId, Number.MAX_SAFE_INTEGER]);
      batchStore.delete(range);
    }
  }
  await txDone(tx);
  return uniqueSortedHosts(kept);
}

export async function addCapture(capture: StoredCapture): Promise<void> {
  const db = await openDb();
  const tx = db.transaction([STORE_CAPTURES], "readwrite");
  tx.objectStore(STORE_CAPTURES).put(capture);
  await txDone(tx);
}

export async function listCaptures(recordingId: string): Promise<StoredCapture[]> {
  const db = await openDb();
  const tx = db.transaction([STORE_CAPTURES], "readonly");
  const idx = tx.objectStore(STORE_CAPTURES).index("by_recording");
  const rows = (await reqToPromise(idx.getAll(IDBKeyRange.only(recordingId)))) as StoredCapture[];
  await txDone(tx);
  return rows.sort((a, b) => a.at - b.at);
}

export async function loadRawRecording(recordingId: string): Promise<LoadedRawRecording | null> {
  const db = await openDb();
  const tx = db.transaction([STORE_RECORDINGS, STORE_STREAMS, STORE_BATCHES, STORE_CAPTURES], "readonly");
  const rec = (await reqToPromise(tx.objectStore(STORE_RECORDINGS).get(recordingId))) as
    | StoredRecording
    | undefined;
  if (!rec) {
    await txDone(tx);
    return null;
  }

  const streamMetas = (await reqToPromise(
    tx.objectStore(STORE_STREAMS).index("by_recording").getAll(IDBKeyRange.only(recordingId)),
  )) as StoredStreamMeta[];

  const captures = (await reqToPromise(
    tx.objectStore(STORE_CAPTURES).index("by_recording").getAll(IDBKeyRange.only(recordingId)),
  )) as StoredCapture[];

  const keptMetas = streamMetas.filter((m) => m.interacted).sort((a, b) => a.startedAt - b.startedAt);
  const batchStore = tx.objectStore(STORE_BATCHES);
  const batchIndex = batchStore.index("by_stream");

  const streams: RecordingStream[] = [];
  for (const meta of keptMetas) {
    const batches = (await reqToPromise(
      batchIndex.getAll(IDBKeyRange.only(meta.streamId)),
    )) as StoredBatch[];
    batches.sort((a, b) => a.seq - b.seq);
    const events: unknown[] = [];
    for (const b of batches) {
      for (const ev of b.events) events.push(ev);
    }
    streams.push({
      meta: {
        streamId: meta.streamId,
        tabId: meta.tabId,
        frameId: meta.frameId,
        topOrigin: meta.topOrigin,
        host: meta.host,
        interacted: meta.interacted,
        startedAt: meta.startedAt,
      },
      events,
    });
  }

  await txDone(tx);

  captures.sort((a, b) => a.at - b.at);
  const captureMetaById: Record<string, CaptureFrameMetadata> = {};
  const captureMarkers: CaptureMarker[] = [];
  for (const c of captures) {
    captureMetaById[c.id] = c.meta;
    captureMarkers.push({ id: c.id, at: c.at, phaseId: c.phaseId, thumb: c.thumb });
  }

  const session: RecordedSession = {
    id: rec.id,
    version: rec.version,
    workflowName: rec.workflowName,
    href: streams[0]?.meta.topOrigin || "",
    startedAt: rec.startedAt,
    endedAt: rec.endedAt ?? Date.now(),
    events: [],
    phases: rec.phases,
    captures: captureMarkers,
    privacy: rec.privacy,
  };

  return {
    recording: rec,
    session,
    streams,
    captureMetaById,
    hosts: uniqueSortedHosts(keptMetas),
  };
}

export async function deleteRecording(recordingId: string): Promise<void> {
  const db = await openDb();
  const tx = db.transaction([STORE_RECORDINGS, STORE_STREAMS, STORE_BATCHES, STORE_CAPTURES], "readwrite");
  tx.objectStore(STORE_RECORDINGS).delete(recordingId);
  await deleteByRecordingIndex(tx.objectStore(STORE_STREAMS), recordingId);
  await deleteByRecordingIndex(tx.objectStore(STORE_BATCHES), recordingId);
  await deleteByRecordingIndex(tx.objectStore(STORE_CAPTURES), recordingId);
  await txDone(tx);
}

export async function deleteOtherRecordings(keepRecordingId: string): Promise<void> {
  const db = await openDb();
  const tx = db.transaction([STORE_RECORDINGS], "readonly");
  const all = (await reqToPromise(tx.objectStore(STORE_RECORDINGS).getAll())) as StoredRecording[];
  await txDone(tx);
  for (const rec of all) {
    if (rec.id !== keepRecordingId) {
      await deleteRecording(rec.id);
    }
  }
}

export async function listAllRecordingIds(): Promise<string[]> {
  const db = await openDb();
  const tx = db.transaction([STORE_RECORDINGS], "readonly");
  const keys = await reqToPromise(tx.objectStore(STORE_RECORDINGS).getAllKeys());
  await txDone(tx);
  return keys.map(String);
}
