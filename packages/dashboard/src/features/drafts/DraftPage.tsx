import { useEffect, useRef, type ReactNode } from "react";

import { StatusPill, type BadgeTone } from "@/components/ui";

import styles from "./Drafts.module.css";

export interface DraftPageProps {
  title: string;
  /** Short status chip above the title. */
  chip?: { tone: BadgeTone; text: string };
  /** One short sentence for screen readers, read out when the state changes. */
  announce?: string;
  /** Focus moves to the title whenever this changes. */
  focusKey: string;
  children?: ReactNode;
}

/**
 * Frame shared by every state of the draft screens: one page title that takes
 * focus when the state changes, and a polite live region for the news.
 */
export function DraftPage({ title, chip, announce, focusKey, children }: DraftPageProps) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus({ preventScroll: false });
  }, [focusKey]);
  return (
    <div className={styles.page}>
      <div className={styles.column}>
        <header className={styles.head}>
          {chip && <StatusPill tone={chip.tone}>{chip.text}</StatusPill>}
          <h1 ref={heading} tabIndex={-1} className={styles.title}>
            {title}
          </h1>
        </header>
        <p role="status" aria-live="polite" className={styles.srOnly}>
          {announce ?? title}
        </p>
        {children}
      </div>
    </div>
  );
}

export function Spinner() {
  return <span className={styles.spinner} aria-hidden="true" />;
}
