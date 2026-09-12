import styles from "./EvidenceThumbnail.module.css";

/*
 * Figma page 03 — Evidence Thumbnail 35:95.
 *
 * Four variants: Default 35:53 · Hover 35:62 · Selected 35:73 · Redacted 35:84.
 * Hover is CSS, so the component takes `selected` and `redacted` and nothing
 * else about state.
 *
 * Not to be confused with the plain 64x44 frame of the same name inside Phase
 * Card 33:94, which is a different thing built in the extension's side panel.
 * Raised as an open decision in docs/handover.md.
 *
 * The browser drawing is the empty state: when a capture exists it fills the
 * frame instead. Figma exports Default as one flattened SVG, but every layer of
 * it is spelled out in the other three variants, so it is drawn from those
 * rather than from an asset URL that expires in a week.
 */

export interface EvidenceThumbnailProps {
  /** data-URI or asset path for the capture. Absent renders the empty frame. */
  src?: string;
  /** 35:84 — the capture holds protected information and is masked. */
  redacted?: boolean;
  selected?: boolean;
  /**
   * What this thumbnail shows, for anyone not looking at it. Required: an
   * evidence image with no description is unusable to a screen reader, and
   * `alt=""` would be a lie here — the image is the content.
   */
  label: string;
  onClick?: () => void;
}

export function EvidenceThumbnail({
  src,
  redacted = false,
  selected = false,
  label,
  onClick,
}: EvidenceThumbnailProps) {
  return (
    <button
      type="button"
      className={styles.thumb}
      data-selected={selected || undefined}
      data-redacted={redacted || undefined}
      aria-pressed={selected}
      onClick={onClick}
    >
      {src ? (
        <img className={styles.capture} src={src} alt={label} />
      ) : (
        /* Browser Bar 35:63, Window Dots 35:64-66, Captured Page 35:67 and the
           three Content Lines 35:68-70. A picture of a captured page, not the
           app's own chrome. */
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

      {/* Inspection Overlay 35:71 / 35:82. Both carry a word, so neither state
          is communicated by colour alone (195:5). */}
      <span className={styles.overlay}>
        <span className={styles.overlayLabel}>{selected ? "Selected" : "Open evidence"}</span>
      </span>

      {/* Redaction Mask 35:93 and its caption 35:94. The caption is the reason
          the mask is not mistaken for a rendering fault. */}
      {redacted && (
        <>
          <span className={styles.mask} aria-hidden="true" />
          <span className={styles.masked}>Sensitive data hidden</span>
        </>
      )}

      {!src && <span className={styles.sr}>{label}</span>}
    </button>
  );
}
