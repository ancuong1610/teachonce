import { useCallback, useId, useRef, useState } from "react";

import { Button } from "./Button";
import { useFocusTrap } from "./useFocusTrap";
import styles from "./EvidenceInspector.module.css";

/*
 * Figma page 05 — Evidence Inspector 133:436.
 * Editing 131:375 ("Censor mode") · Preview 133:398 ("Preview censorship").
 *
 * Draw rectangles over the parts of a capture that must not leave the machine,
 * preview the result, then save.
 *
 * Regions are stored as fractions of the image, never pixels. A capture is
 * displayed at whatever size the modal happens to be, so a pixel rectangle
 * would land somewhere else the next time the same evidence is opened, and
 * somewhere else again when the mask is burned into the full-resolution file.
 *
 * ⚠ This component only draws the masks. Whoever consumes `onSave` must burn
 * them into the image before it is stored or sent: an overlay on top of an
 * intact capture is not redaction, and the repo's hard rules treat exported
 * session data as sensitive. The Editing mask is deliberately translucent so
 * you can see what you are covering; the Preview mask is opaque, and that is
 * the one that represents what gets saved.
 */

export interface CensorRegion {
  id: string;
  /** All four are fractions of the displayed image, 0..1. */
  x: number;
  y: number;
  w: number;
  h: number;
}

export type InspectorMode = "editing" | "preview";

export interface EvidenceInspectorProps {
  /** The capture. */
  src: string;
  /** Describes the capture, e.g. "Phase 1 · Open member list". */
  context: string;
  /** 1-based position in the phase's evidence. */
  index: number;
  total: number;
  regions: CensorRegion[];
  onRegionsChange: (regions: CensorRegion[]) => void;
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

export function EvidenceInspector({
  src,
  context,
  index,
  total,
  regions,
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
  const modalRef = useRef<HTMLDivElement>(null);
  useFocusTrap(modalRef);
  /* 195:5: "Unsaved censor mask is discarded on Cancel", and Escape "closes
     modal/inspector without saving". Regions are owned by the caller, so the
     inspector remembers what they were when it opened and hands that back. */
  const openedWith = useRef(regions);
  const discard = (then: () => void) => {
    onRegionsChange(openedWith.current);
    then();
  };
  const [draft, setDraft] = useState<CensorRegion | null>(null);
  /* The pointer handlers read this instead of the drag state: React has not
     necessarily re-rendered by the time the first move arrives, so a guard on
     the state variable drops the opening frames of every drag. */
  const dragRef = useRef<Drag | null>(null);

  const editing = mode === "editing";

  /** Pointer position as a fraction of the canvas, clamped to it. */
  const point = useCallback((e: { clientX: number; clientY: number }) => {
    const box = canvasRef.current?.getBoundingClientRect();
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
    /* Capture can throw if the pointer is already gone; losing it only costs
       the drag-outside-the-window case, so it must not abort the drag. */
    try {
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    } catch {
      /* no capture; the window listeners below still finish the drag */
    }
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const drag = dragRef.current;
    if (!drag) return;
    const { x, y } = point(e);
    if (drag.kind === "draw") {
      setDraft({ id: "draft", ...rectFrom(drag.originX, drag.originY, x, y) });
    } else {
      onRegionsChange(
        regions.map((r) =>
          r.id === drag.id ? { ...r, ...rectFrom(drag.anchorX, drag.anchorY, x, y) } : r,
        ),
      );
    }
  };

  const onPointerUp = () => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (drag?.kind === "draw" && draft && draft.w > MIN_FRACTION && draft.h > MIN_FRACTION) {
      onRegionsChange([
        ...regions,
        { ...draft, id: `r${Date.now().toString(36)}${regions.length}` },
      ]);
    }
    setDraft(null);
  };

  /** Grabbing a corner drags it; the opposite corner stays put. */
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
      /* see above */
    }
  };

  const shown = draft ? [...regions, draft] : regions;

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
        {/* Header 131:378 */}
        <header className={styles.header}>
          <div className={styles.heading}>
            <h2 id={titleId} className={styles.title}>
              Review captured evidence
            </h2>
            <p className={styles.subtitle}>
              {context} · Image {index} of {total}
            </p>
          </div>

          {/* 137:383 is drawn as one text run. Split into real controls: a
              user has to be able to reach the other images. */}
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

          <p className={styles.mode}>{editing ? "Censor mode" : "Preview censorship"}</p>

          {/* 132:378 is a "×" glyph in the design. Shipped as a button. */}
          <button type="button" className={styles.close} onClick={() => discard(onClose)} aria-label="Close">
            ×
          </button>
        </header>

        {/* Evidence Canvas 131:379 */}
        <div
          ref={canvasRef}
          className={styles.canvas}
          data-editing={editing || undefined}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
        >
          <img className={styles.capture} src={src} alt={`${context}, image ${index} of ${total}`} draggable={false} />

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
              {/* Resize handles 133:394-397 — rendered only where they work. */}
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

        {/* Footer 131:380 */}
        <footer className={styles.footer}>
          <p className={styles.instruction}>
            {editing
              ? "Drag to censor sensitive information before saving."
              : "This is what gets saved. Nothing under a mask leaves this machine."}
          </p>
          <div className={styles.actions}>
            <Button
              type="button"
              variant="secondary"
              disabled={!editing || regions.length === 0}
              onClick={() => onRegionsChange(regions.slice(0, -1))}
            >
              Undo
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={!editing || regions.length === 0}
              onClick={() => onRegionsChange([])}
            >
              Reset
            </Button>
            <Button type="button" variant="secondary" onClick={() => discard(onCancel)}>
              Cancel
            </Button>
            <Button
              type="button"
              variant="primary"
              onClick={() => (editing ? onModeChange("preview") : onSave(regions))}
            >
              {editing ? "Preview" : "Save"}
            </Button>
          </div>
        </footer>
      </div>
    </div>
  );
}
