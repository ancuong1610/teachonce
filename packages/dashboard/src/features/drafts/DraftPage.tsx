import { useEffect, useRef, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { Icon, type IconName } from "@teachonce/shared";

import { Stages } from "@/components/ui";
import type { Progress } from "@/features/library/nextStep";

import styles from "./Drafts.module.css";

export interface DraftPageProps {
  title: string;
  /** Where it stands between Check, Try and Approve. */
  progress?: Progress | null;
  /** The clickable parts of one workflow, in place of the progress line. */
  tabs?: ReactNode;
  /** One short sentence for screen readers, read out when the state changes. */
  announce?: string;
  /** A picture of the state beside the title; the title says it in words. */
  mark?: { icon: IconName; tone: "plain" | "good" | "bad" };
  /** Focus moves to the title whenever this changes. */
  focusKey: string;
  children?: ReactNode;
}

/**
 * Frame shared by every state of the draft screens: one page title that takes
 * focus when the state changes, and a polite live region for the news.
 */
export function DraftPage({ title, progress, tabs, mark, announce, focusKey, children }: DraftPageProps) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus({ preventScroll: false });
  }, [focusKey]);
  return (
    <div className={styles.page}>
      <div className={styles.column}>
        <header className={styles.head}>
          <Link to="/library" state={{ list: true }} className={styles.backLink}>
            <Icon name="arrow-left" size={14} /> All workflows
          </Link>
          <div className={styles.titleRow}>
            {mark && (
              <span className={styles.mark} data-tone={mark.tone} aria-hidden="true">
                <Icon name={mark.icon} size={20} />
              </span>
            )}
            <h1 ref={heading} tabIndex={-1} className={styles.title}>
              {title}
            </h1>
          </div>
          {tabs ?? (progress && <Stages {...progress} />)}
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
