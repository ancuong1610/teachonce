import { useCallback, useEffect, useId, useRef, useState } from "react";
import { MAX_CAPTION_LENGTH, type CensorRegion } from "../types";

import { Button } from "./Button";
import { useFocusTrap } from "./useFocusTrap";
import styles from "./EvidenceInspector.module.css";

export type { CensorRegion };

export type InspectorMode = "editing" | "preview";

export interface EvidenceInspectorProps {
  /** Optional capture identifier; changing it resets local edits to `regions`. */
  captureId?: string;
  /** The capture data URL / src. */
  src: string;
  /** Describes the capture, e.g. "Phase 1 · Open member list". */
  context: string;
  /** 1-based position in the phase's evidence. */
  index: number;
  total: number;
  regions: CensorRegion[];
  /** What this picture means; editable when `onCaptionChange` is given. */
  caption?: string;
  onCaptionChange?: (caption: string) => void;
  /** Called after each finished edit, so the caller can save before Save is pressed. */
  onRegionsChange?: (regions: CensorRegion[]) => void;
  mode: InspectorMode;
  onModeChange: (mode: InspectorMode) => void;
  onPrev?: () => void;
  onNext?: () => void;
  onCancel: () => void;
  onSave: (regions: CensorRegion[]) => void;
  onClose: () => void;
}

/** Below this a drag is a stray click, not a rectangle. */
const MIN_FRACTION = 0.01;

type Drag =
  | { kind: "draw"; originX: number; originY: number }
  | { kind: "resize"; id: string; anchorX: number; anchorY: number };

interface Rect {
  left: number;
  top: number;
  width: number;
  height: number;
}

function computeContainRect(
  containerW: number,
  containerH: number,
  naturalW: number,
  naturalH: number,
): Rect {
  if (containerW <= 0 || containerH <= 0) {
    return { left: 0, top: 0, width: 0, height: 0 };
  }
  if (naturalW <= 0 || naturalH <= 0) {
    return { left: 0, top: 0, width: containerW, height: containerH };
  }
  const scale = Math.min(containerW / naturalW, containerH / naturalH);
  const width = naturalW * scale;
  const height = naturalH * scale;
  return {
    left: (containerW - width) / 2,
    top: (containerH - height) / 2,
    width,
    height,
  };
}

export function EvidenceInspector({
  captureId,
  src,
  context,
  index,
  total,
  regions,
  caption = "",
  onCaptionChange,
  onRegionsChange,
  mode,
  onModeChange,
  onPrev,
  onNext,
  onCancel,
  onSave,
  onClose,
}: EvidenceInspectorProps) {
  const titleId = useId();
  const canvasRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const modalRef = useRef<HTMLDivElement>(null);
  useFocusTrap(modalRef);

  const [localRegions, setLocalRegions] = useState<CensorRegion[]>(() => regions);
  const [draft, setDraft] = useState<CensorRegion | null>(null);
  const [fitRect, setFitRect] = useState<Rect>({ left: 0, top: 0, width: 0, height: 0 });
  const dragRef = useRef<Drag | null>(null);
  const draftRef = useRef<CensorRegion | null>(null);
  draftRef.current = draft;
  const regionsRef = useRef(localRegions);
  regionsRef.current = localRegions;

  const commit = (next: CensorRegion[]) => {
    setLocalRegions(next);
    onRegionsChange?.(next);
  };

  /* Reset local edits if the caller switches captures without unmounting. */
  const prevKeyRef = useRef<string | undefined>(captureId ?? src);
  useEffect(() => {
    const nextKey = captureId ?? src;
    if (prevKeyRef.current !== nextKey) {
      prevKeyRef.current = nextKey;
      setLocalRegions(regions);
      setDraft(null);
      dragRef.current = null;
    }
  }, [captureId, src, regions]);

  const measureFit = useCallback(() => {
    const canvas = canvasRef.current;
    const img = imgRef.current;
    if (!canvas) return;
    const cw = canvas.clientWidth;
    const ch = canvas.clientHeight;
    const nw = img?.naturalWidth ?? 0;
    const nh = img?.naturalHeight ?? 0;
    setFitRect(computeContainRect(cw, ch, nw, nh));
  }, []);

  useEffect(() => {
    measureFit();
    const canvas = canvasRef.current;
    if (!canvas || typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", measureFit);
      return () => window.removeEventListener("resize", measureFit);
    }
    const ro = new ResizeObserver(() => measureFit());
    ro.observe(canvas);
    return () => ro.disconnect();
  }, [measureFit, src]);

  const editing = mode === "editing";

  /** Pointer position as a fraction of the fitted image rectangle, clamped to [0, 1]. */
  const point = useCallback((e: { clientX: number; clientY: number }) => {
    const stageBox = stageRef.current?.getBoundingClientRect();
    const fallbackBox = canvasRef.current?.getBoundingClientRect();
    const box = stageBox && stageBox.width > 0 && stageBox.height > 0 ? stageBox : fallbackBox;
    if (!box || box.width === 0 || box.height === 0) return { x: 0, y: 0 };
    return {
      x: Math.min(1, Math.max(0, (e.clientX - box.left) / box.width)),
      y: Math.min(1, Math.max(0, (e.clientY - box.top) / box.height)),
    };
  }, []);

  const rectFrom = (ax: number, ay: number, bx: number, by: number) => ({
    x: Math.min(ax, bx),
    y: Math.min(ay, by),
    w: Math.abs(bx - ax),
    h: Math.abs(by - ay),
  });

  const onPointerDown = (e: React.PointerEvent) => {
    if (!editing || e.button !== 0) return;
    const { x, y } = point(e);
    dragRef.current = { kind: "draw", originX: x, originY: y };
    setDraft({ id: "draft", x, y, w: 0, h: 0 });
    try {
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    } catch {
      /* no capture; continue without it */
    }
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const drag = dragRef.current;
    if (!drag) return;
    const { x, y } = point(e);
    if (drag.kind === "draw") {
      setDraft({ id: "draft", ...rectFrom(drag.originX, drag.originY, x, y) });
    } else {
      setLocalRegions((prev) =>
        prev.map((r) =>
          r.id === drag.id ? { ...r, ...rectFrom(drag.anchorX, drag.anchorY, x, y) } : r,
        ),
      );
    }
  };

  const onPointerUp = () => {
    const drag = dragRef.current;
    const currentDraft = draftRef.current;
    dragRef.current = null;
    if (
      drag?.kind === "draw" &&
      currentDraft &&
      currentDraft.w > MIN_FRACTION &&
      currentDraft.h > MIN_FRACTION
    ) {
      const prev = regionsRef.current;
      commit([...prev, { ...currentDraft, id: `r${Date.now().toString(36)}${prev.length}` }]);
    } else if (drag?.kind === "resize") {
      onRegionsChange?.(regionsRef.current);
    }
    setDraft(null);
  };

  const grabCorner = (e: React.PointerEvent, r: CensorRegion, cx: 0 | 1, cy: 0 | 1) => {
    if (!editing) return;
    e.stopPropagation();
    dragRef.current = {
      kind: "resize",
      id: r.id,
      anchorX: cx === 0 ? r.x + r.w : r.x,
      anchorY: cy === 0 ? r.y + r.h : r.y,
    };
    try {
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    } catch {
      /* ignore */
    }
  };

  const discard = (then: () => void) => {
    setLocalRegions(regions);
    setDraft(null);
    dragRef.current = null;
    then();
  };

  const shown = draft ? [...localRegions, draft] : localRegions;

  return (
    <div className={styles.backdrop} role="presentation">
      <div
        ref={modalRef}
        className={styles.modal}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={(e) => {
          if (e.key === "Escape") discard(onClose);
        }}
      >
        <header className={styles.header}>
          <div className={styles.heading}>
            <h2 id={titleId} className={styles.title}>
              {editing ? "Black out private details" : "This is what will be sent"}
            </h2>
            {onCaptionChange && (
              <label className={styles.caption}>
                <span aria-hidden="true">✎</span>
                <input
                  className={styles.captionInput}
                  aria-label="What this picture shows"
                  placeholder="What does this picture show? (optional)"
                  value={caption}
                  maxLength={MAX_CAPTION_LENGTH}
                  onChange={(e) => onCaptionChange(e.target.value)}
                />
              </label>
            )}
            <p className={styles.subtitle}>
              {context} · Image {index} of {total}
            </p>
          </div>

          <div className={styles.pager}>
            <button
              type="button"
              className={styles.pagerBtn}
              onClick={onPrev}
              disabled={!onPrev || index <= 1}
              aria-label="Previous image"
            >
              ‹
            </button>
            <span className={styles.pagerCount}>
              {index} / {total}
            </span>
            <button
              type="button"
              className={styles.pagerBtn}
              onClick={onNext}
              disabled={!onNext || index >= total}
              aria-label="Next image"
            >
              ›
            </button>
          </div>

          <button
            type="button"
            className={styles.close}
            onClick={() => discard(onClose)}
            aria-label="Close"
          >
            ×
          </button>
        </header>

        <div ref={canvasRef} className={styles.canvas}>
          <img
            ref={imgRef}
            className={styles.capture}
            src={src}
            alt={`${context}, image ${index} of ${total}`}
            draggable={false}
            onLoad={measureFit}
          />

          <div
            ref={stageRef}
            className={styles.stage}
            data-editing={editing || undefined}
            data-testid="evidence-stage"
            style={
              fitRect.width > 0 && fitRect.height > 0
                ? {
                    left: `${fitRect.left}px`,
                    top: `${fitRect.top}px`,
                    width: `${fitRect.width}px`,
                    height: `${fitRect.height}px`,
                  }
                : { inset: 0 }
            }
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
          >
            {shown.map((r) => (
              <div
                key={r.id}
                className={styles.region}
                style={{
                  left: `${r.x * 100}%`,
                  top: `${r.y * 100}%`,
                  width: `${r.w * 100}%`,
                  height: `${r.h * 100}%`,
                }}
              >
                {editing &&
                  r.id !== "draft" &&
                  ([
                    [0, 0],
                    [1, 0],
                    [0, 1],
                    [1, 1],
                  ] as const).map(([cx, cy]) => (
                    <span
                      key={`${cx}${cy}`}
                      className={styles.handle}
                      data-cx={cx}
                      data-cy={cy}
                      onPointerDown={(e) => grabCorner(e, r, cx, cy)}
                    />
                  ))}
              </div>
            ))}
          </div>
        </div>

        <footer className={styles.footer}>
          <p className={styles.instruction}>
            {editing
              ? "Drag a box over names, amounts or anything else TeachOnce should not see. Then press Save."
              : "Whatever is under a black box never leaves this computer."}
          </p>
          <div className={styles.actions}>
            <Button
              type="button"
              variant="secondary"
              disabled={!editing || localRegions.length === 0}
              onClick={() => commit(localRegions.slice(0, -1))}
            >
              Undo
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={!editing || localRegions.length === 0}
              onClick={() => commit([])}
            >
              Reset
            </Button>
            <Button type="button" variant="secondary" onClick={() => discard(onCancel)}>
              Cancel
            </Button>
            <Button
              type="button"
              variant="secondary"
              onClick={() => onModeChange(editing ? "preview" : "editing")}
            >
              {editing ? "Preview" : "Edit boxes"}
            </Button>
            <Button type="button" variant="primary" onClick={() => onSave(localRegions)}>
              Save
            </Button>
          </div>
        </footer>
      </div>
    </div>
  );
}
