import { Outlet } from "react-router-dom";

import styles from "./AppShell.module.css";

/*
 * No global chrome: ref 04 renders the page edge-to-edge and ref 05 carries its
 * own header. Navigation happens through each screen (breadcrumb / actions).
 */
export function AppShell() {
  return (
    <div className={styles.shell}>
      <main className={styles.stage}>
        <Outlet />
      </main>
    </div>
  );
}
