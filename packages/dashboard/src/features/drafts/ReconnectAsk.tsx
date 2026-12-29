import { useEffect, useRef, useState } from "react";

import { Icon } from "@teachonce/shared";

import { Button, Surface } from "@/components/ui";

import { APP_LABEL, needsSignIn } from "./connections";
import styles from "./Drafts.module.css";
import { getConnections, type ConnectionEntry } from "./runsApi";

interface ReconnectAskProps {
  apps: string[];
  refreshKey: unknown;
}

/* Asks the user to sign in again when Google access for an app this workflow uses has ended. */
export function ReconnectAsk({ apps, refreshKey }: ReconnectAskProps) {
  const [connections, setConnections] = useState<ConnectionEntry[]>([]);
  const reqRef = useRef(0);
  const appsKey = [...new Set(apps)].sort().join(",");

  useEffect(() => {
    const load = () => {
      const req = ++reqRef.current;
      getConnections()
        .then((data) => {
          if (req !== reqRef.current) return;
          setConnections(Array.isArray(data) ? data : []);
        })
        .catch(() => {
          /* Keep what is shown: a failed check says nothing about access. */
        });
    };

    if (!appsKey) return;
    load();
    window.addEventListener("focus", load);
    window.addEventListener("teachonce:apps-changed", load);
    return () => {
      reqRef.current += 1;
      window.removeEventListener("focus", load);
      window.removeEventListener("teachonce:apps-changed", load);
    };
  }, [appsKey, refreshKey]);

  const used = appsKey ? appsKey.split(",") : [];
  const expired = needsSignIn(connections, used);
  if (expired.length === 0) return null;

  return (
    <Surface role="alert" padding="lg" className={`${styles.card} ${styles.failed}`}>
      {expired.map((app) => {
        const label = APP_LABEL[app];
        return (
          <div key={app} className={styles.section}>
            <h2 className={styles.h2}>
              <Icon name="info" size={16} /> {label} needs you to sign in again
            </h2>
            <p className={styles.body}>
              TeachOnce&apos;s access to {label} has ended, so this workflow cannot use it until you
              do.
            </p>
            <div className={styles.actions}>
              <Button
                type="button"
                variant="primary"
                size="md"
                onClick={() =>
                  window.dispatchEvent(new CustomEvent("teachonce:open-apps", { detail: app }))
                }
              >
                Sign in to {label} again
              </Button>
            </div>
          </div>
        );
      })}
    </Surface>
  );
}
