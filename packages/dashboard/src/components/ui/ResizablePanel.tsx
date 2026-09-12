import type { PointerEvent as ReactPointerEvent, ReactNode } from "react";
import { useCallback, useRef, useState } from "react";

import { Icon } from "@teachonce/shared";
import styles from "./ResizablePanel.module.css";

export interface ResizablePanelProps {
  title: string;
  description?: string;
  children?: ReactNode;
  /** Open width in px; the user can drag between minWidth and maxWidth. */
  defaultWidth?: number;
  minWidth?: number;
  maxWidth?: number;
  className?: string;
}

const CLOSED_WIDTH = 48;

/*
 * Figma page 02 — Resizable Panel 21:56. Closed 48 / Open 360 / Resizing 420.
 *
 * Resizing is a live drag, not a prop: pointer capture keeps the drag alive
 * when the cursor leaves the 16px handle, which is the whole reason a bare
 * mousemove listener feels broken on fast drags.
 *
 * 195:5 — the grip is 16px wide visually but its hit area is padded out to
 * 44x44. The visual size and the target size are deliberately different.
 */
export function ResizablePanel({
  title,
  description,
  children,
  defaultWidth = 360,
  minWidth = 280,
  maxWidth = 560,
  className,
}: ResizablePanelProps) {
  const [open, setOpen] = useState(true);
  const [width, setWidth] = useState(defaultWidth);
  const [resizing, setResizing] = useState(false);
  const start = useRef({ x: 0, w: 0 });
  /* The guard lives in a ref, not in `resizing`. State does not update until
     React re-renders, so a closure-based check drops every pointermove that
     lands before that render — the first frames of a fast drag. */
  const dragging = useRef(false);

  const onPointerDown = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      if (!open) return;
      e.preventDefault();
      // Capture keeps the drag alive past the 16px handle, but it can throw
      // (a pointer id the browser does not own). Never let that abort the
      // drag — without the guard the whole resize silently does nothing.
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
      } catch {
        /* fall back to plain pointermove on the handle */
      }
      start.current = { x: e.clientX, w: width };
      dragging.current = true;
      setResizing(true);
    },
    [open, width],
  );

  const onPointerMove = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      if (!dragging.current) return;
      // Panel is right-anchored, so dragging left makes it wider.
      const next = start.current.w - (e.clientX - start.current.x);
      setWidth(Math.min(maxWidth, Math.max(minWidth, next)));
    },
    [minWidth, maxWidth],
  );

  const endResize = useCallback((e: ReactPointerEvent<HTMLDivElement>) => {
    try {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId);
      }
    } catch {
      /* nothing to release */
    }
    dragging.current = false;
    setResizing(false);
  }, []);

  return (
    <aside
      className={`${styles.panel} ${className ?? ""}`}
      data-state={resizing ? "resizing" : open ? "open" : "closed"}
      style={{ width: open ? width : CLOSED_WIDTH }}
    >
      <div
        className={styles.handle}
        role="separator"
        aria-orientation="vertical"
        aria-label={`Resize ${title}`}
        aria-valuenow={width}
        aria-valuemin={minWidth}
        aria-valuemax={maxWidth}
        tabIndex={0}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endResize}
        onPointerCancel={endResize}
        onKeyDown={(e) => {
          if (e.key === "ArrowLeft") setWidth((w) => Math.min(maxWidth, w + 16));
          if (e.key === "ArrowRight") setWidth((w) => Math.max(minWidth, w - 16));
        }}
      >
        <span className={styles.grip} aria-hidden="true" />
      </div>

      {open ? (
        <div className={styles.content}>
          <h2 className={styles.title}>{title}</h2>
          {description && <p className={styles.description}>{description}</p>}
          {children}
        </div>
      ) : (
        <button
          type="button"
          className={styles.openButton}
          aria-label={`Open ${title}`}
          onClick={() => setOpen(true)}
        >
          <Icon name="browser" size={16} />
        </button>
      )}

      {open && (
        <button
          type="button"
          className={styles.collapse}
          aria-label={`Collapse ${title}`}
          onClick={() => setOpen(false)}
        >
          <Icon name="chevron-right" size={16} />
        </button>
      )}
    </aside>
  );
}
