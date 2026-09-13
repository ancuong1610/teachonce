import { Outlet, useMatches } from "react-router-dom";

import styles from "./AppShell.module.css";

/*
 * Figma page 05 — Top Bar 56:3, which every 1600x900 product frame carries.
 *
 * Figma names it "Chrome Extension Shell / Top Bar" and its right-hand pill
 * reads "Chrome extension". That is not true of this surface: the recorder is
 * the extension, and the dashboard is a web app on its own origin. A page that
 * announces itself as something it is not is the same mistake as the fake
 * window chrome that was removed earlier, so the pill keeps its shape and
 * position and tells the truth instead. Raised in docs/handover.md.
 */
export function AppShell() {
  /* A route that draws its own product header opts out of this one; two
     stacked brand bars is what Test Lab looked like before this check. */
  const ownChrome = useMatches().some(
    (m) => (m.handle as { ownChrome?: boolean } | undefined)?.ownChrome,
  );
  return (
    <div className={styles.shell}>
      {!ownChrome && (
        <header className={styles.topBar}>
          <span className={styles.product}>TeachOnce</span>
          <span className={styles.spacer} />
          <span className={styles.scope}>
            <span className={styles.scopeDot} aria-hidden="true" />
            Dashboard
          </span>
        </header>
      )}
      <main className={styles.stage}>
        <Outlet />
      </main>
    </div>
  );
}
