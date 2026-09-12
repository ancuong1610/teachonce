import type { ReactNode } from "react";
import { useRef, useState } from "react";

import styles from "./Sheet.module.css";

export interface SheetProps {
  title: string;
  description?: string;
  /** Compact 360px (20:32) or Standard 420px (20:72). */
  width?: "compact" | "standard";
  footer?: ReactNode;
  children: ReactNode;
  className?: string;
}

/*
 * Figma page 02 — Sheet 20:112. Width(Compact|Standard) x Scroll(Resting|Scrolled).
 *
 * Scroll is NOT a prop. The Scrolled variant is only the header separating
 * itself once content has moved, so the sheet detects it from its own scroll
 * position. Making it a prop would mean every screen in Step 5 has to remember
 * to wire it, and the first one to forget ships a header that never separates.
 */
export function Sheet({
  title,
  description,
  width = "compact",
  footer,
  children,
  className,
}: SheetProps) {
  const bodyRef = useRef<HTMLDivElement>(null);
  const [scrolled, setScrolled] = useState(false);

  return (
    <section
      className={`${styles.sheet} ${styles[width]} ${className ?? ""}`}
      data-scrolled={scrolled ? "true" : undefined}
    >
      <header className={styles.header}>
        <h2 className={styles.title}>{title}</h2>
        {description && <p className={styles.description}>{description}</p>}
      </header>

      <div
        ref={bodyRef}
        className={styles.body}
        onScroll={(e) => setScrolled(e.currentTarget.scrollTop > 0)}
      >
        {children}
      </div>

      {footer && <footer className={styles.footer}>{footer}</footer>}
    </section>
  );
}
