import { Replayer, type eventWithTime } from "rrweb";

import type { CaptureFrameMetadata, CensorRegion, RecordedSession, RecordingStream } from "../types";
import {
  aspectRatiosMatch,
  cleanMultiStreamSession,
  cleanRecordedSession,
  computeLabelsByPhaseFromExtracted,
  computeMaskDrops,
  computeMultiStreamMaskDrops,
  extractCleanedMultiStreamRecording,
  extractCleanedRecording,
  findViewportAtTimestamp,
  hasSnapshotAtOrBefore,
  type LabelsByPhase,
  type PageRecord,
  type ViewportSize,
} from "./scrub";

export const MAX_IMAGE_WIDTH = 1600;
export const JPEG_QUALITY = 0.8;

interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

function boxesIntersect(a: Box, b: Box): boolean {
  if (a.right <= a.left || a.bottom <= a.top) return false;
  if (b.right <= b.left || b.bottom <= b.top) return false;
  return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Could not load capture image."));
    img.src = src;
  });
}

export async function getImageSize(dataUrl: string): Promise<ViewportSize | null> {
  try {
    const img = await loadImage(dataUrl);
    const width = img.naturalWidth || img.width;
    const height = img.naturalHeight || img.height;
    if (width <= 0 || height <= 0) return null;
    return { width, height };
  } catch {
    return null;
  }
}

/**
 * Burns any mask regions as opaque black (`#000000`) at full natural resolution
 * first, then downscales to at most 1600 px wide and encodes as JPEG 0.8.
 */
export async function processCaptureImage(
  dataUrl: string,
  regions: CensorRegion[],
): Promise<string> {
  const img = await loadImage(dataUrl);
  const natW = img.naturalWidth || img.width;
  const natH = img.naturalHeight || img.height;
  if (natW <= 0 || natH <= 0) {
    throw new Error("Capture image has invalid dimensions.");
  }

  // Step 1: burn masks at full resolution so hidden pixels are gone before downscaling.
  const fullCanvas = document.createElement("canvas");
  fullCanvas.width = natW;
  fullCanvas.height = natH;
  const fullCtx = fullCanvas.getContext("2d");
  if (!fullCtx) {
    throw new Error("Could not create a 2D canvas context.");
  }

  fullCtx.drawImage(img, 0, 0, natW, natH);
  const valid = regions.filter((r) => r.w > 0 && r.h > 0);
  if (valid.length > 0) {
    fullCtx.fillStyle = "#000000";
    for (const r of valid) {
      const x1 = Math.max(0, Math.floor(r.x * natW));
      const y1 = Math.max(0, Math.floor(r.y * natH));
      const x2 = Math.min(natW, Math.ceil((r.x + r.w) * natW));
      const y2 = Math.min(natH, Math.ceil((r.y + r.h) * natH));
      if (x2 > x1 && y2 > y1) {
        fullCtx.fillRect(x1, y1, x2 - x1, y2 - y1);
      }
    }
  }

  // Step 2: downscale to at most 1600 px wide and encode as JPEG 0.8.
  if (natW <= MAX_IMAGE_WIDTH) {
    return fullCanvas.toDataURL("image/jpeg", JPEG_QUALITY);
  }

  const scale = MAX_IMAGE_WIDTH / natW;
  const outW = MAX_IMAGE_WIDTH;
  const outH = Math.max(1, Math.round(natH * scale));
  const outCanvas = document.createElement("canvas");
  outCanvas.width = outW;
  outCanvas.height = outH;
  const outCtx = outCanvas.getContext("2d");
  if (!outCtx) {
    throw new Error("Could not create a 2D canvas context.");
  }
  outCtx.drawImage(fullCanvas, 0, 0, outW, outH);
  return outCanvas.toDataURL("image/jpeg", JPEG_QUALITY);
}

/**
 * Computes an element's bounding box in the top replayer document's viewport
 * coordinates, accounting for ancestor iframe offsets including clientLeft/clientTop.
 */
function getElementBoxInRoot(el: Element, rootDoc: Document): Box {
  const rect = el.getBoundingClientRect();
  let left = rect.left;
  let top = rect.top;
  let right = rect.right;
  let bottom = rect.bottom;

  let win = el.ownerDocument?.defaultView ?? null;
  while (win && win !== rootDoc.defaultView) {
    let frameEl: Element | null = null;
    try {
      frameEl = win.frameElement;
    } catch {
      frameEl = null;
    }
    if (!frameEl) break;
    const fRect = frameEl.getBoundingClientRect();
    const dx = fRect.left + frameEl.clientLeft;
    const dy = fRect.top + frameEl.clientTop;
    left += dx;
    right += dx;
    top += dy;
    bottom += dy;
    win = frameEl.ownerDocument?.defaultView ?? null;
  }

  return { left, top, right, bottom };
}

/**
 * Rebuilds the recorded page at `timestamp` with rrweb's `Replayer` and checks
 * only the interacted controls of `page` by id through the replayer mirror.
 * Fails closed (`dropAll: true`) if the page cannot be rebuilt or if image size
 * and viewport are unknown or do not match.
 */
export async function inspectMaskedControlsAtCapture(
  events: unknown[],
  page: PageRecord,
  timestamp: number,
  regions: CensorRegion[],
  imageSize: ViewportSize | null,
): Promise<{ droppedOriginalIds: Set<number>; dropAll: boolean }> {
  const valid = regions.filter((r) => r.w > 0 && r.h > 0);
  if (valid.length === 0) {
    return { droppedOriginalIds: new Set<number>(), dropAll: false };
  }

  const viewport = findViewportAtTimestamp(events, timestamp);
  if (!viewport || !imageSize || !hasSnapshotAtOrBefore(events, timestamp)) {
    return { droppedOriginalIds: new Set<number>(), dropAll: true };
  }

  if (!aspectRatiosMatch(imageSize.width, imageSize.height, viewport)) {
    return { droppedOriginalIds: new Set<number>(), dropAll: true };
  }

  const firstTimestamp = events.reduce<number>((min, ev) => {
    if (
      typeof ev === "object" &&
      ev !== null &&
      "timestamp" in ev &&
      typeof (ev as { timestamp: unknown }).timestamp === "number"
    ) {
      return Math.min(min, (ev as { timestamp: number }).timestamp);
    }
    return min;
  }, Infinity);

  if (!Number.isFinite(firstTimestamp)) {
    return { droppedOriginalIds: new Set<number>(), dropAll: true };
  }

  const container = document.createElement("div");
  container.setAttribute("aria-hidden", "true");
  container.style.position = "fixed";
  container.style.left = "-99999px";
  container.style.top = "0";
  container.style.width = `${viewport.width}px`;
  container.style.height = `${viewport.height}px`;
  container.style.overflow = "hidden";
  container.style.pointerEvents = "none";
  container.style.visibility = "hidden";
  document.body.appendChild(container);

  let replayer: Replayer | null = null;
  try {
    replayer = new Replayer(events as eventWithTime[], {
      root: container,
      skipInactive: false,
      showWarning: false,
      showDebug: false,
      blockClass: "rr-block",
      UNSAFE_replayCanvas: false,
      useVirtualDom: false,
      liveMode: false,
    });

    const iframe = replayer.iframe;
    if (!iframe) {
      return { droppedOriginalIds: new Set<number>(), dropAll: true };
    }

    iframe.setAttribute("sandbox", "allow-same-origin");
    iframe.style.width = `${viewport.width}px`;
    iframe.style.height = `${viewport.height}px`;
    iframe.style.transform = "none";
    iframe.style.border = "0";

    replayer.pause(Math.max(0, timestamp - firstTimestamp));

    await new Promise<void>((resolve) => {
      if (typeof requestAnimationFrame === "function") {
        requestAnimationFrame(() => resolve());
      } else {
        setTimeout(resolve, 0);
      }
    });

    const doc = iframe.contentDocument;
    if (!doc || !doc.body) {
      return { droppedOriginalIds: new Set<number>(), dropAll: true };
    }

    const mirror = replayer.getMirror();
    const targetBoxes: Box[] = valid.map((r) => ({
      left: r.x * viewport.width,
      top: r.y * viewport.height,
      right: (r.x + r.w) * viewport.width,
      bottom: (r.y + r.h) * viewport.height,
    }));

    const droppedOriginalIds = new Set<number>();
    const checkedIds = new Set<number>();

    for (const control of page.controls) {
      if (checkedIds.has(control.originalId)) continue;
      checkedIds.add(control.originalId);

      const node = mirror.getNode(control.originalId);
      if (!node || node.nodeType !== Node.ELEMENT_NODE) continue;

      const box = getElementBoxInRoot(node as Element, doc);
      if (targetBoxes.some((target) => boxesIntersect(box, target))) {
        droppedOriginalIds.add(control.originalId);
      }
    }

    return { droppedOriginalIds, dropAll: false };
  } catch {
    return { droppedOriginalIds: new Set<number>(), dropAll: true };
  } finally {
    try {
      replayer?.destroy();
    } catch {
      /* ignore teardown errors */
    }
    container.remove();
  }
}

/**
 * Computes the distinct labels that will be sent after applying the current
 * masks, so the review page can show them accurately before sending.
 */
export async function computeVisibleLabelsInBrowser(
  session: RecordedSession,
  redactionsByCaptureId: Record<string, CensorRegion[]>,
): Promise<string[]> {
  const initial = extractCleanedRecording(session.events);
  const maskDrops = await computeMaskDrops(
    session,
    initial.pages,
    redactionsByCaptureId,
    {
      getImageSize,
      inspectMaskedControls: inspectMaskedControlsAtCapture,
    },
  );
  const filtered = extractCleanedRecording(session.events, {
    droppedControls: maskDrops.droppedControls,
    droppedPages: maskDrops.droppedPages,
  });
  return filtered.labels;
}

/**
 * Cleans a `RecordedSession` in the browser: inspects masked controls, burns
 * masks, downscales/encodes captures as JPEG 0.8 (<= 1600 px wide), and builds
 * the flat minimal recording with `review` metadata.
 */
export function cleanRecordedSessionInBrowser(
  session: RecordedSession,
  redactionsByCaptureId: Record<string, CensorRegion[]>,
  options: {
    taskDescription?: string;
    reviewedAt: number;
    removedLabels?: Iterable<string>;
  },
): Promise<RecordedSession> {
  return cleanRecordedSession(session, redactionsByCaptureId, options, {
    processImage: processCaptureImage,
    getImageSize,
    inspectMaskedControls: inspectMaskedControlsAtCapture,
  });
}

export async function computeVisibleLabelsMultiStreamInBrowser(
  session: Pick<RecordedSession, "captures">,
  streams: RecordingStream[],
  captureMetaById: Record<string, CaptureFrameMetadata>,
  redactionsByCaptureId: Record<string, CensorRegion[]>,
  customEvents?: unknown[],
): Promise<string[]> {
  const initial = extractCleanedMultiStreamRecording(streams, { customEvents });
  const maskDrops = await computeMultiStreamMaskDrops(
    session,
    streams,
    initial.streams,
    redactionsByCaptureId,
    captureMetaById,
    {
      getImageSize,
      inspectMaskedControls: inspectMaskedControlsAtCapture,
    },
  );
  const filtered = extractCleanedMultiStreamRecording(streams, {
    droppedControlsByStream: maskDrops.droppedControlsByStream,
    droppedPagesByStream: maskDrops.droppedPagesByStream,
    customEvents,
  });
  return filtered.labels;
}

export async function computeVisibleLabelsByPhaseMultiStreamInBrowser(
  session: Pick<RecordedSession, "captures" | "phases">,
  streams: RecordingStream[],
  captureMetaById: Record<string, CaptureFrameMetadata>,
  redactionsByCaptureId: Record<string, CensorRegion[]>,
  customEvents?: unknown[],
): Promise<LabelsByPhase> {
  const initial = extractCleanedMultiStreamRecording(streams, { customEvents });
  const maskDrops = await computeMultiStreamMaskDrops(
    session,
    streams,
    initial.streams,
    redactionsByCaptureId,
    captureMetaById,
    {
      getImageSize,
      inspectMaskedControls: inspectMaskedControlsAtCapture,
    },
  );
  const filtered = extractCleanedMultiStreamRecording(streams, {
    droppedControlsByStream: maskDrops.droppedControlsByStream,
    droppedPagesByStream: maskDrops.droppedPagesByStream,
    customEvents,
  });
  return computeLabelsByPhaseFromExtracted(
    filtered.events,
    filtered.labels,
    session.phases,
  );
}

export function cleanMultiStreamSessionInBrowser(
  session: RecordedSession,
  streams: RecordingStream[],
  captureMetaById: Record<string, CaptureFrameMetadata>,
  redactionsByCaptureId: Record<string, CensorRegion[]>,
  options: {
    taskDescription?: string;
    reviewedAt: number;
    removedLabels?: Iterable<string>;
    customEvents?: unknown[];
  },
): Promise<RecordedSession> {
  return cleanMultiStreamSession(
    session,
    streams,
    captureMetaById,
    redactionsByCaptureId,
    options,
    {
      processImage: processCaptureImage,
      getImageSize,
      inspectMaskedControls: inspectMaskedControlsAtCapture,
    },
  );
}
