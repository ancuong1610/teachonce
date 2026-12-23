import type {
  CaptureFrameMetadata,
  CensorRegion,
  RecordedSession,
  RecordingStream,
  RecordingStreamMeta,
  SessionReview,
} from "../types";
import { computeControlLabel, getRole, isControlNode, isPasswordNode } from "./labelRules";
import {
  PageTree,
  RRWEB_NODE_DOCUMENT,
  RRWEB_NODE_ELEMENT,
  isRecord,
  type PrivateNode,
} from "./pageTree";

export { RRWEB_NODE_DOCUMENT, RRWEB_NODE_ELEMENT, RRWEB_NODE_TEXT } from "./pageTree";

export const RRWEB_EVENT_FULL_SNAPSHOT = 2;
export const RRWEB_EVENT_INCREMENTAL = 3;
export const RRWEB_EVENT_META = 4;
export const RRWEB_EVENT_CUSTOM = 5;

export const RRWEB_INC_MUTATION = 0;
export const RRWEB_INC_MOUSE_INTERACTION = 2;
export const RRWEB_INC_VIEWPORT_RESIZE = 4;
export const RRWEB_INC_INPUT = 5;
export const RRWEB_MOUSE_CLICK = 2;

/** Sentinel id used for clicks outside any control (never present in snapshot). */
export const OUTSIDE_CONTROL_ID = -1;

export interface ViewportSize {
  width: number;
  height: number;
}

export interface InteractedControl {
  id: number;
  originalId: number;
  tagName: string;
  type?: string;
  role?: string;
  label: string | null;
}

export interface PageRecord {
  index: number;
  docId: number;
  startTimestamp: number;
  snapshotTimestamp: number | null;
  viewport: ViewportSize | null;
  controls: InteractedControl[];
}

interface ExtractOptions {
  droppedControls?: Set<string>;
  droppedPages?: Set<number>;
  removedLabels?: Set<string>;
}

interface OutputSlot {
  kind: "snapshot" | "event";
  pageIndex?: number;
  event?: Record<string, unknown>;
}

/** Reduce a URL string to its origin (`scheme://host[:port]`). Returns `""` if invalid. */
export function toOrigin(href: string): string {
  if (!href || typeof href !== "string") return "";
  try {
    const parsed = new URL(href);
    return parsed.origin === "null" ? "" : parsed.origin;
  } catch {
    return "";
  }
}

function readViewport(data: Record<string, unknown>): ViewportSize | null {
  const { width, height } = data;
  if (
    typeof width === "number" &&
    Number.isFinite(width) &&
    width > 0 &&
    typeof height === "number" &&
    Number.isFinite(height) &&
    height > 0
  ) {
    return { width, height };
  }
  return null;
}

/** Finds recorded viewport size from latest Meta or ViewportResize at or before `timestamp`. */
export function findViewportAtTimestamp(
  events: unknown[],
  timestamp: number,
): ViewportSize | null {
  let bestTime = -Infinity;
  let best: ViewportSize | null = null;

  for (const ev of events) {
    if (!isRecord(ev) || !isRecord(ev.data)) continue;
    const t = ev.timestamp;
    if (typeof t !== "number" || !Number.isFinite(t) || t > timestamp) continue;
    const isMeta = ev.type === RRWEB_EVENT_META;
    const isResize =
      ev.type === RRWEB_EVENT_INCREMENTAL && ev.data.source === RRWEB_INC_VIEWPORT_RESIZE;
    if (!isMeta && !isResize) continue;
    const vp = readViewport(ev.data);
    if (vp && t >= bestTime) {
      bestTime = t;
      best = vp;
    }
  }
  return best;
}

export function hasSnapshotAtOrBefore(events: unknown[], timestamp: number): boolean {
  return events.some(
    (ev) =>
      isRecord(ev) &&
      ev.type === RRWEB_EVENT_FULL_SNAPSHOT &&
      typeof ev.timestamp === "number" &&
      Number.isFinite(ev.timestamp) &&
      ev.timestamp <= timestamp,
  );
}

/** Checks whether image dimensions match viewport aspect ratio within `tolerance` (default 5%). */
export function aspectRatiosMatch(
  imageWidth: number,
  imageHeight: number,
  viewport: ViewportSize,
  tolerance = 0.05,
): boolean {
  if (imageWidth <= 0 || imageHeight <= 0 || viewport.width <= 0 || viewport.height <= 0) {
    return false;
  }
  const imgRatio = imageWidth / imageHeight;
  const vpRatio = viewport.width / viewport.height;
  return Math.abs(imgRatio - vpRatio) / vpRatio <= tolerance;
}

/**
 * Walks raw rrweb events once, keeping a private DOM tree per page.
 * Emits only Meta (origin + viewport), flat FullSnapshot of interacted controls,
 * Click (no coordinates), Input (text "", deduplicated runs, no passwords), and
 * teachonce-* custom events.
 */
export function extractCleanedRecording(
  events: unknown[],
  options: ExtractOptions = {},
): { events: unknown[]; pages: PageRecord[]; labels: string[] } {
  const droppedControls = options.droppedControls ?? new Set<string>();
  const droppedPages = options.droppedPages ?? new Set<number>();
  const removedLabels = options.removedLabels ?? new Set<string>();

  const pages: PageRecord[] = [];
  const slots: OutputSlot[] = [];
  const tree = new PageTree();

  let currentPage: PageRecord | null = null;
  const getCurrentPage = (): PageRecord | null => currentPage;
  let controlKeyToId = new Map<string, number>();
  let lastInputOutId: number | null = null;
  let lastViewport: ViewportSize | null = null;

  const startNewPage = (timestamp: number): PageRecord => {
    tree.reset();
    controlKeyToId = new Map<string, number>();
    lastInputOutId = null;
    const page: PageRecord = {
      index: pages.length,
      docId: 1,
      startTimestamp: timestamp,
      snapshotTimestamp: null,
      viewport: lastViewport ? { ...lastViewport } : null,
      controls: [],
    };
    pages.push(page);
    currentPage = page;
    return page;
  };

  const registerControl = (page: PageRecord, control: PrivateNode): number => {
    const rawLabel = computeControlLabel(control, tree.nodes);
    const maskedOut =
      droppedPages.has(page.index) || droppedControls.has(`${page.index}:${control.id}`);
    const label = rawLabel && !maskedOut && !removedLabels.has(rawLabel) ? rawLabel : null;

    const dedupeKey = `${control.id}\0${label ?? ""}`;
    const existingId = controlKeyToId.get(dedupeKey);
    if (existingId !== undefined) return existingId;

    const firstForOriginal = !page.controls.some((c) => c.originalId === control.id);
    const outId = firstForOriginal ? control.id : tree.allocSynthId();
    controlKeyToId.set(dedupeKey, outId);

    const typeAttr = control.attributes.type?.trim() || undefined;
    const roleAttr = getRole(control);
    page.controls.push({
      id: outId,
      originalId: control.id,
      tagName: control.tagName ?? "div",
      ...(typeAttr ? { type: typeAttr } : {}),
      ...(roleAttr ? { role: roleAttr } : {}),
      label,
    });
    return outId;
  };

  for (const ev of events) {
    if (!isRecord(ev) || !isRecord(ev.data)) continue;
    const { type, timestamp, data } = ev;
    if (typeof timestamp !== "number" || !Number.isFinite(timestamp)) continue;

    if (type === RRWEB_EVENT_META) {
      const vp = readViewport(data);
      if (vp) lastViewport = vp;
      const page = startNewPage(timestamp);
      if (vp) page.viewport = { ...vp };
      slots.push({
        kind: "event",
        event: {
          type: RRWEB_EVENT_META,
          timestamp,
          data: {
            href: typeof data.href === "string" ? toOrigin(data.href) : "",
            ...(vp ?? {}),
          },
        },
      });
      continue;
    }

    if (type === RRWEB_EVENT_FULL_SNAPSHOT) {
      const existing = getCurrentPage();
      const page =
        !existing || existing.snapshotTimestamp !== null
          ? startNewPage(timestamp)
          : existing;
      page.snapshotTimestamp = timestamp;
      if (isRecord(data.node)) {
        const root = tree.registerNode(data.node, null);
        if (root) page.docId = root.id;
      }
      slots.push({
        kind: "snapshot",
        pageIndex: page.index,
        event: { type: RRWEB_EVENT_FULL_SNAPSHOT, timestamp },
      });
      continue;
    }

    if (type === RRWEB_EVENT_CUSTOM) {
      const tag = data.tag;
      if (typeof tag !== "string" || !tag.startsWith("teachonce-")) continue;
      lastInputOutId = null;
      const rawPayload = isRecord(data.payload) ? data.payload : {};
      const payload: Record<string, unknown> = {};
      if (typeof rawPayload.id === "string") payload.id = rawPayload.id;
      if (typeof rawPayload.phaseId === "string") payload.phaseId = rawPayload.phaseId;
      if (tag === "teachonce-phase-cut" && typeof rawPayload.title === "string") {
        payload.title = rawPayload.title;
      }
      slots.push({
        kind: "event",
        event: { type: RRWEB_EVENT_CUSTOM, timestamp, data: { tag, payload } },
      });
      continue;
    }

    if (type !== RRWEB_EVENT_INCREMENTAL) continue;

    if (data.source === RRWEB_INC_VIEWPORT_RESIZE) {
      const vp = readViewport(data);
      if (vp) {
        lastViewport = vp;
        const active = getCurrentPage();
        if (active) active.viewport = { ...vp };
      }
      continue;
    }

    if (data.source === RRWEB_INC_MUTATION) {
      tree.applyMutation(data);
      continue;
    }

    if (data.source === RRWEB_INC_MOUSE_INTERACTION && data.type === RRWEB_MOUSE_CLICK) {
      lastInputOutId = null;
      const page = currentPage ?? startNewPage(timestamp);
      const control =
        typeof data.id === "number" ? tree.findAncestor(data.id, isControlNode) : null;
      const outId = control ? registerControl(page, control) : OUTSIDE_CONTROL_ID;
      slots.push({
        kind: "event",
        event: {
          type: RRWEB_EVENT_INCREMENTAL,
          timestamp,
          data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: outId },
        },
      });
      continue;
    }

    if (data.source === RRWEB_INC_INPUT && typeof data.id === "number") {
      const target = tree.nodes.get(data.id);
      if (target && isPasswordNode(target)) continue;
      const control = tree.findAncestor(data.id, isControlNode);
      if (control && isPasswordNode(control)) continue;

      const page = currentPage ?? startNewPage(timestamp);
      const outId = control ? registerControl(page, control) : OUTSIDE_CONTROL_ID;

      if (lastInputOutId === outId && slots.length > 0) {
        const prev = slots[slots.length - 1];
        if (prev.kind === "event" && prev.event && typeof data.isChecked === "boolean") {
          (prev.event.data as Record<string, unknown>).isChecked = data.isChecked;
        }
        continue;
      }

      lastInputOutId = outId;
      const outData: Record<string, unknown> = { source: RRWEB_INC_INPUT, id: outId, text: "" };
      if (typeof data.isChecked === "boolean") outData.isChecked = data.isChecked;
      slots.push({
        kind: "event",
        event: { type: RRWEB_EVENT_INCREMENTAL, timestamp, data: outData },
      });
    }
  }

  const outputEvents = slots.map((slot) => {
    if (slot.kind !== "snapshot" || slot.pageIndex === undefined) return slot.event;
    const page = pages[slot.pageIndex];
    return {
      type: RRWEB_EVENT_FULL_SNAPSHOT,
      timestamp: slot.event!.timestamp,
      data: {
        node: {
          id: page.docId,
          type: RRWEB_NODE_DOCUMENT,
          childNodes: page.controls.map((c) => {
            const attributes: Record<string, string> = {};
            if (c.type) attributes.type = c.type;
            if (c.role) attributes.role = c.role;
            if (c.label) attributes["aria-label"] = c.label;
            return { id: c.id, type: RRWEB_NODE_ELEMENT, tagName: c.tagName, attributes, childNodes: [] };
          }),
        },
      },
    };
  });

  const labelSet = new Set<string>();
  for (const page of pages) {
    for (const c of page.controls) {
      if (c.label) labelSet.add(c.label);
    }
  }

  return { events: outputEvents, pages, labels: [...labelSet] };
}

function findPageIndexAtTimestamp(pages: PageRecord[], timestamp: number): number | null {
  let best: number | null = null;
  for (const page of pages) {
    if (page.startTimestamp <= timestamp) best = page.index;
  }
  return best;
}

export interface CleanSessionDeps {
  processImage: (dataUrl: string, regions: CensorRegion[]) => Promise<string>;
  getImageSize: (dataUrl: string) => Promise<ViewportSize | null>;
  inspectMaskedControls: (
    events: unknown[],
    page: PageRecord,
    timestamp: number,
    regions: CensorRegion[],
    imageSize: ViewportSize | null,
  ) => Promise<{ droppedOriginalIds: Set<number>; dropAll: boolean }>;
}

export async function computeMaskDrops(
  session: RecordedSession,
  pages: PageRecord[],
  redactionsByCaptureId: Record<string, CensorRegion[]>,
  deps: Pick<CleanSessionDeps, "getImageSize" | "inspectMaskedControls">,
): Promise<{ droppedControls: Set<string>; droppedPages: Set<number> }> {
  const droppedControls = new Set<string>();
  const droppedPages = new Set<number>();

  for (const capture of session.captures) {
    const regions = (redactionsByCaptureId[capture.id] ?? []).filter((r) => r.w > 0 && r.h > 0);
    if (regions.length === 0) continue;

    const pageIndex = findPageIndexAtTimestamp(pages, capture.at);
    if (pageIndex === null || pages[pageIndex].controls.length === 0) continue;

    const imageSize = await deps.getImageSize(capture.thumb).catch(() => null);
    try {
      const result = await deps.inspectMaskedControls(
        session.events,
        pages[pageIndex],
        capture.at,
        regions,
        imageSize,
      );
      if (result.dropAll) {
        droppedPages.add(pageIndex);
      } else {
        for (const origId of result.droppedOriginalIds) {
          droppedControls.add(`${pageIndex}:${origId}`);
        }
      }
    } catch {
      droppedPages.add(pageIndex);
    }
  }

  return { droppedControls, droppedPages };
}

/**
 * Cleans a `RecordedSession`: computes mask drops, re-extracts events without
 * masked/removed labels, burns masks & re-encodes captures, attaches `review`.
 */
export async function cleanRecordedSession(
  session: RecordedSession,
  redactionsByCaptureId: Record<string, CensorRegion[]>,
  options: {
    taskDescription?: string;
    reviewedAt: number;
    maxDescriptionLength?: number;
    removedLabels?: Iterable<string>;
  },
  deps: CleanSessionDeps,
): Promise<RecordedSession> {
  const maxDesc = options.maxDescriptionLength ?? 1000;
  const initial = extractCleanedRecording(session.events);
  const maskDrops = await computeMaskDrops(session, initial.pages, redactionsByCaptureId, deps);
  const extracted = extractCleanedRecording(session.events, {
    droppedControls: maskDrops.droppedControls,
    droppedPages: maskDrops.droppedPages,
    removedLabels: new Set(options.removedLabels ?? []),
  });

  const captures = [];
  for (const capture of session.captures) {
    const regions = (redactionsByCaptureId[capture.id] ?? []).filter((r) => r.w > 0 && r.h > 0);
    captures.push({ ...capture, thumb: await deps.processImage(capture.thumb, regions) });
  }

  const trimmed = options.taskDescription?.trim();
  const review: SessionReview = {
    approved: true,
    allowedForAI: true,
    reviewedAt: options.reviewedAt,
    ...(trimmed ? { taskDescription: trimmed.slice(0, maxDesc) } : {}),
  };

  return {
    id: session.id,
    version: session.version,
    workflowName: session.workflowName,
    href: toOrigin(session.href),
    startedAt: session.startedAt,
    endedAt: session.endedAt,
    events: extracted.events,
    phases: session.phases.map((p) => ({ id: p.id, at: p.at, title: p.title })),
    captures,
    privacy: { ...session.privacy },
    review,
  };
}

export interface MultiStreamExtractOptions {
  droppedControlsByStream?: Map<string, Set<string>>;
  droppedPagesByStream?: Map<string, Set<number>>;
  removedLabels?: Set<string>;
  /** Authoritative background-level teachonce-* custom events (phase-cut, capture). */
  customEvents?: unknown[];
}

export interface MultiStreamExtractResult {
  events: unknown[];
  streams: Array<{
    meta: RecordingStreamMeta;
    pages: PageRecord[];
  }>;
  labels: string[];
}

type MergedItem =
  | {
      kind: "interaction";
      streamIdx: number;
      pageIndex: number;
      timestamp: number;
      order: number;
      topOrigin: string;
      viewport: ViewportSize | null;
      controls: InteractedControl[];
      event: Record<string, unknown>;
    }
  | {
      kind: "custom";
      timestamp: number;
      order: number;
      event: Record<string, unknown>;
    };

function sanitizeCustomEvent(ev: unknown): Record<string, unknown> | null {
  if (!isRecord(ev) || !isRecord(ev.data)) return null;
  if (ev.type !== RRWEB_EVENT_CUSTOM) return null;
  if (typeof ev.timestamp !== "number" || !Number.isFinite(ev.timestamp)) return null;
  const tag = ev.data.tag;
  if (typeof tag !== "string" || !tag.startsWith("teachonce-")) return null;
  const rawPayload = isRecord(ev.data.payload) ? ev.data.payload : {};
  const payload: Record<string, unknown> = {};
  if (typeof rawPayload.id === "string") payload.id = rawPayload.id;
  if (typeof rawPayload.phaseId === "string") payload.phaseId = rawPayload.phaseId;
  if (tag === "teachonce-phase-cut" && typeof rawPayload.title === "string") {
    payload.title = rawPayload.title;
  }
  return {
    type: RRWEB_EVENT_CUSTOM,
    timestamp: ev.timestamp,
    data: { tag, payload },
  };
}

/**
 * Cleans each stream independently with `extractCleanedRecording`, merges them
 * by timestamp into a single flat event list, writes a fresh Meta + flat
 * FullSnapshot whenever the active document changes, uses the top page origin
 * for every frame Meta href, and assigns globally unique node ids across the
 * whole output (preserving `-1` for clicks/inputs outside a control).
 */
export function extractCleanedMultiStreamRecording(
  streams: RecordingStream[],
  options: MultiStreamExtractOptions = {},
): MultiStreamExtractResult {
  const droppedControlsByStream = options.droppedControlsByStream ?? new Map<string, Set<string>>();
  const droppedPagesByStream = options.droppedPagesByStream ?? new Map<string, Set<number>>();
  const removedLabels = options.removedLabels ?? new Set<string>();

  const perStreamMeta: Array<{ meta: RecordingStreamMeta; pages: PageRecord[] }> = [];
  const items: MergedItem[] = [];
  const labelSet = new Set<string>();
  let globalOrder = 0;

  for (let streamIdx = 0; streamIdx < streams.length; streamIdx += 1) {
    const stream = streams[streamIdx];
    const topOrigin = toOrigin(stream.meta.topOrigin);
    const extracted = extractCleanedRecording(stream.events, {
      droppedControls: droppedControlsByStream.get(stream.meta.streamId),
      droppedPages: droppedPagesByStream.get(stream.meta.streamId),
      removedLabels,
    });
    perStreamMeta.push({ meta: stream.meta, pages: extracted.pages });
    for (const label of extracted.labels) labelSet.add(label);

    let pageIdx = -1;
    let lastMetaAdvancedPage = false;
    let activeViewport: ViewportSize | null = null;
    let activeControls: InteractedControl[] = [];

    for (const rawEv of extracted.events) {
      if (!isRecord(rawEv) || !isRecord(rawEv.data)) continue;
      const t = rawEv.timestamp;
      if (typeof t !== "number" || !Number.isFinite(t)) continue;

      if (rawEv.type === RRWEB_EVENT_META) {
        pageIdx += 1;
        lastMetaAdvancedPage = true;
        const page = extracted.pages[pageIdx];
        activeControls = page?.controls ?? [];
        activeViewport = readViewport(rawEv.data) ?? page?.viewport ?? null;
        continue;
      }

      if (rawEv.type === RRWEB_EVENT_FULL_SNAPSHOT) {
        if (!lastMetaAdvancedPage) {
          pageIdx += 1;
        }
        lastMetaAdvancedPage = false;
        const page = extracted.pages[pageIdx];
        activeControls = page?.controls ?? [];
        if (!activeViewport && page?.viewport) activeViewport = page.viewport;
        continue;
      }

      if (rawEv.type === RRWEB_EVENT_CUSTOM) {
        if (options.customEvents === undefined) {
          const cleanCustom = sanitizeCustomEvent(rawEv);
          if (cleanCustom) {
            items.push({
              kind: "custom",
              timestamp: t,
              order: globalOrder++,
              event: cleanCustom,
            });
          }
        }
        continue;
      }

      if (rawEv.type === RRWEB_EVENT_INCREMENTAL) {
        if (pageIdx < 0) {
          pageIdx = 0;
          activeControls = extracted.pages[0]?.controls ?? [];
          if (!activeViewport) activeViewport = extracted.pages[0]?.viewport ?? null;
        }
        lastMetaAdvancedPage = false;
        items.push({
          kind: "interaction",
          streamIdx,
          pageIndex: pageIdx,
          timestamp: t,
          order: globalOrder++,
          topOrigin,
          viewport: activeViewport ? { ...activeViewport } : null,
          controls: activeControls,
          event: rawEv,
        });
      }
    }
  }

  if (options.customEvents !== undefined) {
    for (const ev of options.customEvents) {
      const cleanCustom = sanitizeCustomEvent(ev);
      if (cleanCustom) {
        items.push({
          kind: "custom",
          timestamp: cleanCustom.timestamp as number,
          order: globalOrder++,
          event: cleanCustom,
        });
      }
    }
  }

  items.sort((a, b) => a.timestamp - b.timestamp || a.order - b.order);

  const outputEvents: unknown[] = [];
  let activeDocKey: string | null = null;
  let activeIdMap = new Map<number, number>();
  let nextGlobalId = 1;

  for (const item of items) {
    if (item.kind === "custom") {
      outputEvents.push(item.event);
      continue;
    }

    const docKey = `${item.streamIdx}:${item.pageIndex}`;
    if (docKey !== activeDocKey) {
      activeDocKey = docKey;
      activeIdMap = new Map<number, number>();
      const docId = nextGlobalId++;
      const childNodes = item.controls.map((c) => {
        const gid = nextGlobalId++;
        activeIdMap.set(c.id, gid);
        const attributes: Record<string, string> = {};
        if (c.type) attributes.type = c.type;
        if (c.role) attributes.role = c.role;
        if (c.label) attributes["aria-label"] = c.label;
        return {
          id: gid,
          type: RRWEB_NODE_ELEMENT,
          tagName: c.tagName,
          attributes,
          childNodes: [],
        };
      });

      outputEvents.push({
        type: RRWEB_EVENT_META,
        timestamp: item.timestamp,
        data: {
          href: item.topOrigin,
          ...(item.viewport ?? {}),
        },
      });
      outputEvents.push({
        type: RRWEB_EVENT_FULL_SNAPSHOT,
        timestamp: item.timestamp,
        data: {
          node: {
            id: docId,
            type: RRWEB_NODE_DOCUMENT,
            childNodes,
          },
        },
      });
    }

    const data = item.event.data as Record<string, unknown>;
    const rawId = typeof data.id === "number" ? data.id : OUTSIDE_CONTROL_ID;
    const mappedId =
      rawId === OUTSIDE_CONTROL_ID
        ? OUTSIDE_CONTROL_ID
        : (activeIdMap.get(rawId) ?? OUTSIDE_CONTROL_ID);

    outputEvents.push({
      ...item.event,
      data: {
        ...data,
        id: mappedId,
      },
    });
  }

  return {
    events: outputEvents,
    streams: perStreamMeta,
    labels: [...labelSet],
  };
}

function addToMapSet<K, V>(map: Map<K, Set<V>>, key: K, value: V): void {
  let set = map.get(key);
  if (!set) {
    set = new Set<V>();
    map.set(key, set);
  }
  set.add(value);
}

/**
 * Computes per-stream mask drops for captures across tabs and frames.
 * A screenshot only affects streams from the same tab.
 * If a screenshot of a tab has at least one mask, every control inside an
 * embedded frame (frameId !== 0) of that tab loses its label for the whole
 * recording. Top-page controls (frameId === 0) keep the existing mask rule.
 */
export async function computeMultiStreamMaskDrops(
  session: Pick<RecordedSession, "captures">,
  streams: RecordingStream[],
  streamPages: Array<{ meta: RecordingStreamMeta; pages: PageRecord[] }>,
  redactionsByCaptureId: Record<string, CensorRegion[]>,
  captureMetaById: Record<string, CaptureFrameMetadata>,
  deps: Pick<CleanSessionDeps, "getImageSize" | "inspectMaskedControls">,
): Promise<{
  droppedControlsByStream: Map<string, Set<string>>;
  droppedPagesByStream: Map<string, Set<number>>;
}> {
  const droppedControlsByStream = new Map<string, Set<string>>();
  const droppedPagesByStream = new Map<string, Set<number>>();

  const streamById = new Map<string, RecordingStream>();
  for (const s of streams) streamById.set(s.meta.streamId, s);

  for (const capture of session.captures) {
    const regions = (redactionsByCaptureId[capture.id] ?? []).filter((r) => r.w > 0 && r.h > 0);
    if (regions.length === 0) continue;

    const capMeta = captureMetaById[capture.id];
    if (!capMeta) {
      // Unknown tab for this screenshot — fail closed on all active pages at capture time
      // and on every embedded frame page for the whole recording.
      for (const entry of streamPages) {
        if (entry.meta.frameId !== 0) {
          for (let p = 0; p < entry.pages.length; p += 1) {
            addToMapSet(droppedPagesByStream, entry.meta.streamId, p);
          }
          continue;
        }
        const pageIndex = findPageIndexAtTimestamp(entry.pages, capture.at);
        if (pageIndex !== null) {
          addToMapSet(droppedPagesByStream, entry.meta.streamId, pageIndex);
        }
      }
      continue;
    }

    const tabEntries = streamPages.filter((e) => e.meta.tabId === capMeta.tabId);
    if (tabEntries.length === 0) continue;

    // Embedded frame rule: if a screenshot of this tab has at least one mask,
    // every control inside an embedded frame of this tab loses its label for
    // the whole recording.
    for (const entry of tabEntries) {
      if (entry.meta.frameId !== 0) {
        for (let p = 0; p < entry.pages.length; p += 1) {
          addToMapSet(droppedPagesByStream, entry.meta.streamId, p);
        }
      }
    }

    // Top-page rule: pick the top-frame stream whose active page at capture.at
    // started most recently (breaking ties by stream startedAt), so A -> B -> A
    // back/forward navigation always attributes the capture to the right visit.
    let topEntry: { meta: RecordingStreamMeta; pages: PageRecord[] } | undefined;
    let topPageIndex: number | null = null;
    let topPageStart = -Infinity;
    for (const entry of tabEntries) {
      if (entry.meta.frameId !== 0) continue;
      if (entry.meta.startedAt > capture.at) continue;
      const idx = findPageIndexAtTimestamp(entry.pages, capture.at);
      if (idx === null) continue;
      const pageStart = entry.pages[idx]?.startTimestamp ?? entry.meta.startedAt;
      const isBetter =
        !topEntry ||
        pageStart > topPageStart ||
        (pageStart === topPageStart && entry.meta.startedAt >= topEntry.meta.startedAt);
      if (isBetter) {
        topEntry = entry;
        topPageIndex = idx;
        topPageStart = pageStart;
      }
    }
    if (!topEntry || topPageIndex === null) continue;

    const pageIndex = topPageIndex;
    const page = topEntry.pages[pageIndex];
    if (!page || page.controls.length === 0) continue;

    const stream = streamById.get(topEntry.meta.streamId);
    if (!stream) {
      addToMapSet(droppedPagesByStream, topEntry.meta.streamId, pageIndex);
      continue;
    }

    const imageSize = await deps.getImageSize(capture.thumb).catch(() => null);
    try {
      const result = await deps.inspectMaskedControls(
        stream.events,
        page,
        capture.at,
        regions,
        imageSize,
      );
      if (result.dropAll) {
        addToMapSet(droppedPagesByStream, topEntry.meta.streamId, pageIndex);
      } else {
        for (const origId of result.droppedOriginalIds) {
          addToMapSet(droppedControlsByStream, topEntry.meta.streamId, `${pageIndex}:${origId}`);
        }
      }
    } catch {
      addToMapSet(droppedPagesByStream, topEntry.meta.streamId, pageIndex);
    }
  }

  return { droppedControlsByStream, droppedPagesByStream };
}

export interface LabelsByPhase {
  /** Deduplicated visible button names grouped by phase id, in order of appearance. */
  byPhaseId: Record<string, string[]>;
  /** Visible button names that could not be tied to any phase. */
  otherLabels: string[];
}

/**
 * Attributes visible labels from an already-filtered multi-stream event list
 * (`extractCleanedMultiStreamRecording` output) to the phase active when each
 * interaction occurred. Because it reads the filtered output directly, any
 * label removed by a redaction mask or user removal can never reappear.
 */
export function computeLabelsByPhaseFromExtracted(
  events: unknown[],
  labels: string[],
  phases: Array<{ id: string; at: number }>,
): LabelsByPhase {
  const byPhaseSets = new Map<string, Set<string>>();
  for (const p of phases) byPhaseSets.set(p.id, new Set());
  const otherSet = new Set<string>();
  const attributed = new Set<string>();
  const allowed = new Set(labels);

  let activeLabels = new Map<number, string>();

  const findPhaseId = (timestamp: number): string | null => {
    let bestId: string | null = null;
    for (const p of phases) {
      if (p.at <= timestamp) bestId = p.id;
    }
    return bestId;
  };

  for (const ev of events) {
    if (!isRecord(ev) || !isRecord(ev.data)) continue;
    const { type, timestamp, data } = ev;

    if (type === RRWEB_EVENT_FULL_SNAPSHOT) {
      activeLabels = new Map<number, string>();
      const node = data.node;
      if (isRecord(node) && Array.isArray(node.childNodes)) {
        for (const child of node.childNodes) {
          if (!isRecord(child) || typeof child.id !== "number") continue;
          const attrs = child.attributes;
          if (!isRecord(attrs)) continue;
          const label = attrs["aria-label"];
          if (typeof label === "string" && label.length > 0 && allowed.has(label)) {
            activeLabels.set(child.id, label);
          }
        }
      }
      continue;
    }

    if (type !== RRWEB_EVENT_INCREMENTAL || typeof timestamp !== "number") continue;
    const rawId = data.id;
    if (typeof rawId !== "number" || rawId === OUTSIDE_CONTROL_ID) continue;
    const label = activeLabels.get(rawId);
    if (!label) continue;

    attributed.add(label);
    const phaseId = findPhaseId(timestamp);
    if (phaseId) {
      let set = byPhaseSets.get(phaseId);
      if (!set) {
        set = new Set();
        byPhaseSets.set(phaseId, set);
      }
      set.add(label);
    } else {
      otherSet.add(label);
    }
  }

  // Edge case: any label present in the cleaned label list but not tied to an event.
  for (const label of labels) {
    if (!attributed.has(label)) {
      otherSet.add(label);
    }
  }

  const byPhaseId: Record<string, string[]> = {};
  for (const [id, set] of byPhaseSets) {
    byPhaseId[id] = [...set];
  }
  return { byPhaseId, otherLabels: [...otherSet] };
}

/**
 * Cleans a multi-stream recording into the standard `RecordedSession` upload format.
 */
export async function cleanMultiStreamSession(
  session: RecordedSession,
  streams: RecordingStream[],
  captureMetaById: Record<string, CaptureFrameMetadata>,
  redactionsByCaptureId: Record<string, CensorRegion[]>,
  options: {
    taskDescription?: string;
    reviewedAt: number;
    maxDescriptionLength?: number;
    removedLabels?: Iterable<string>;
    customEvents?: unknown[];
  },
  deps: CleanSessionDeps,
): Promise<RecordedSession> {
  const maxDesc = options.maxDescriptionLength ?? 1000;
  const initial = extractCleanedMultiStreamRecording(streams, {
    customEvents: options.customEvents,
  });
  const maskDrops = await computeMultiStreamMaskDrops(
    session,
    streams,
    initial.streams,
    redactionsByCaptureId,
    captureMetaById,
    deps,
  );
  const extracted = extractCleanedMultiStreamRecording(streams, {
    droppedControlsByStream: maskDrops.droppedControlsByStream,
    droppedPagesByStream: maskDrops.droppedPagesByStream,
    removedLabels: new Set(options.removedLabels ?? []),
    customEvents: options.customEvents,
  });

  const captures = [];
  for (const capture of session.captures) {
    const regions = (redactionsByCaptureId[capture.id] ?? []).filter((r) => r.w > 0 && r.h > 0);
    captures.push({ ...capture, thumb: await deps.processImage(capture.thumb, regions) });
  }

  const trimmed = options.taskDescription?.trim();
  const review: SessionReview = {
    approved: true,
    allowedForAI: true,
    reviewedAt: options.reviewedAt,
    ...(trimmed ? { taskDescription: trimmed.slice(0, maxDesc) } : {}),
  };

  return {
    id: session.id,
    version: session.version,
    workflowName: session.workflowName,
    href: toOrigin(session.href),
    startedAt: session.startedAt,
    endedAt: session.endedAt,
    events: extracted.events,
    phases: session.phases.map((p) => ({ id: p.id, at: p.at, title: p.title })),
    captures,
    privacy: { ...session.privacy },
    review,
  };
}
