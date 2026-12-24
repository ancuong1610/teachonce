import { useState } from "react";

import { Button } from "@/components/ui";
import { TextField } from "@/components/ui/Field";
import styles from "@/components/ui/CreateWorkflowSetup.module.css";

const PLACES = [
  { name: "Gmail", url: "https://mail.google.com/" },
  { name: "Google Sheets", url: "https://docs.google.com/spreadsheets/" },
] as const;

/* "example.com" is meant as a web address; anything else is not. */
function webAddress(text: string): string | null {
  const raw = text.trim();
  if (!raw || /\s/.test(raw)) return null;
  try {
    const url = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
    return url.hostname.includes(".") ? url.href : null;
  } catch {
    return null;
  }
}

export interface StartPickerProps {
  onCancel: () => void;
  onStart: (name: string, url: string) => void;
  busy?: boolean;
}

/** One question before recording: where does the task start? */
export function StartPicker({ onCancel, onStart, busy = false }: StartPickerProps) {
  const [link, setLink] = useState("");
  const url = webAddress(link);

  return (
    <form
      className={styles.card}
      onSubmit={(e) => {
        e.preventDefault();
        if (url && !busy) onStart(new URL(url).hostname, url);
      }}
    >
      <div className={styles.header}>
        <h2 className={styles.title}>Where does the task start?</h2>
        <p className={styles.subtitle}>
          The page opens in a new tab. Press Record there and do the task once.
        </p>
      </div>

      <div className={styles.actions}>
        {PLACES.map((place) => (
          <Button
            key={place.name}
            type="button"
            variant="secondary"
            disabled={busy}
            onClick={() => onStart(`${place.name} task`, place.url)}
          >
            {place.name}
          </Button>
        ))}
      </div>

      <div className={styles.form}>
        <TextField
          label="Or paste a link"
          placeholder="https://..."
          value={link}
          onChange={(e) => setLink(e.target.value)}
        />
      </div>

      <div className={styles.actions}>
        <Button type="button" variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" disabled={!url || busy}>
          Open link
        </Button>
      </div>
    </form>
  );
}
