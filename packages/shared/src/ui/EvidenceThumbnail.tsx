import { useEffect, useRef, useState } from "react";
import type { CensorRegion } from "../types";
import styles from "./EvidenceThumbnail.module.css";

const THUMB_RATIO = 160 / 100;

export interface EvidenceThumbnailProps {
  /** data-URI or asset path for the capture. Absent renders the empty frame. */
  src?: string;
  /** 35:84 — the capture holds protected information and is masked. */
  redacted?: boolean;
  /** Real mask rectangles (fractions 0..1 of the image). When provided, drawn at real positions. */
  regions?: CensorRegion[];
  selected?: boolean;
  /**
   * What this thumbnail shows, for anyone not looking at it. Required: an
   * evidence image with no description is unusable to a screen reader, and
   * `alt=""` would be a lie here — the image is the content.
   */
  label: string;
  /** Replaces the hover text; pass "" for none. */
  overlayLabel?: string;
  onClick?: () => void;
}

export function EvidenceThumbnail({
  src,
  redacted = false,
  regions,
  selected = false,
  label,
  overlayLabel,
  onClick,
}: EvidenceThumbnailProps) {
  const realMasks = (regions ?? []).filter((r) => r.w > 0 && r.h > 0);
  const hasRealMasks = realMasks.length > 0;
  const imgRef = useRef<HTMLImageElement | null>(null);
  const [naturalSize, setNaturalSize] = useState<{ width: number; height: number } | null>(null);

  useEffect(() => {
    const img = imgRef.current;
    if (img && img.complete && img.naturalWidth > 0 && img.naturalHeight > 0) {
      setNaturalSize({ width: img.naturalWidth, height: img.naturalHeight });
    } else {
      setNaturalSize(null);
    }
  }, [src]);

  const mediaStyle = naturalSize
    ? naturalSize.width / naturalSize.height >= THUMB_RATIO
      ? {
          width: "100%",
          height: "auto",
          aspectRatio: `${naturalSize.width} / ${naturalSize.height}`,
        }
      : {
          width: "auto",
          height: "100%",
          aspectRatio: `${naturalSize.width} / ${naturalSize.height}`,
        }
    : undefined;

  return (
    <button
      type="button"
      className={styles.thumb}
      data-selected={selected || undefined}
      data-redacted={redacted || hasRealMasks || undefined}
      aria-pressed={selected}
      onClick={onClick}
    >
      {src ? (
        <span className={styles.mediaBox} style={mediaStyle}>
          <img
            ref={imgRef}
            className={styles.capture}
            src={src}
            alt={label}
            onLoad={(e) => {
              const el = e.currentTarget;
              if (el.naturalWidth > 0 && el.naturalHeight > 0) {
                setNaturalSize({ width: el.naturalWidth, height: el.naturalHeight });
              }
            }}
          />
          {hasRealMasks && (
            <span className={styles.realMasks} aria-hidden="true">
              {realMasks.map((r) => (
                <span
                  key={r.id}
                  className={styles.realMaskBox}
                  style={{
                    left: `${r.x * 100}%`,
                    top: `${r.y * 100}%`,
                    width: `${r.w * 100}%`,
                    height: `${r.h * 100}%`,
                  }}
                />
              ))}
            </span>
          )}
        </span>
      ) : (
        <span className={styles.frame} aria-hidden="true">
          <span className={styles.bar}>
            <span className={styles.dot} data-dot="1" />
            <span className={styles.dot} data-dot="2" />
            <span className={styles.dot} data-dot="3" />
          </span>
          <span className={styles.page}>
            <span className={styles.line} data-line="1" />
            <span className={styles.line} data-line="2" />
            <span className={styles.line} data-line="3" />
          </span>
        </span>
      )}

      <span className={styles.overlay}>
        <span className={styles.overlayLabel}>{overlayLabel ?? (selected ? "Selected" : "Open evidence")}</span>
      </span>

      {!hasRealMasks && redacted && (
        <>
          <span className={styles.mask} aria-hidden="true" />
          <span className={styles.masked}>Sensitive data hidden</span>
        </>
      )}

      {!src && <span className={styles.sr}>{label}</span>}
    </button>
  );
}
