import type { CensorRegion, RecordedSession, SessionReview } from "../types";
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
