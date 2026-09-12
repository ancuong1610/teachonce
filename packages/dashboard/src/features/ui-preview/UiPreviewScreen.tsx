import { useState } from "react";

import { Icon } from "@teachonce/shared";
import {
  Button,
  IconButton,
  ResizablePanel,
  SelectField,
  Sheet,
  StatusPill,
  TextAreaField,
  TextField,
  Toggle,
  Tooltip,
} from "@/components/ui";
import styles from "./UiPreviewScreen.module.css";

/*
 * Scratch route for page 02. Not a product screen and not in the Figma — it
 * exists so every primitive is looked at with human eyes before it ships, and
 * so a reviewer can compare against the component set without hunting through
 * the app for a live instance.
 */
const SIZES = ["sm", "md", "lg"] as const;
const VARIANTS = ["primary", "secondary", "ghost"] as const;
const TONES = ["neutral", "success", "recording", "warning", "stopped"] as const;
const TONE_LABEL: Record<(typeof TONES)[number], string> = {
  neutral: "Ready",
  success: "Completed",
  recording: "Recording",
  warning: "Needs review",
  stopped: "Stopped",
};

export function UiPreviewScreen() {
  const [on, setOn] = useState(true);
  const [text, setText] = useState("Anna Demo");

  return (
    <div className={styles.page}>
      <header className={styles.head}>
        <h1>Page 02 — Core Components</h1>
        <p>Scratch route. Every variant from the Figma component sets, rendered from props.</p>
      </header>

      <section className={styles.block}>
        <h2>Button — 9:36 / 9:67 / 9:98</h2>
        {VARIANTS.map((v) => (
          <div className={styles.row} key={v}>
            <span className={styles.rowLabel}>{v}</span>
            {SIZES.map((s) => (
              <Button key={s} variant={v} size={s}>
                Button
              </Button>
            ))}
            <Button variant={v} size="md" disabled>
              Disabled
            </Button>
            <Button variant={v} size="md" icon="plus">
              With icon
            </Button>
          </div>
        ))}
      </section>

      <section className={styles.block}>
        <h2>Icon Button — 14:65</h2>
        <div className={styles.row}>
          {SIZES.map((s) => (
            <IconButton key={s} icon="plus" label={`Add (${s})`} size={s} />
          ))}
          <IconButton icon="plus" label="Disabled" disabled />
          <span className={styles.note}>hover / press / focus me</span>
        </div>
      </section>

      <section className={styles.block}>
        <h2>Status Badge — 15:47</h2>
        <div className={styles.row}>
          {TONES.map((t) => (
            <StatusPill key={t} tone={t}>
              {TONE_LABEL[t]}
            </StatusPill>
          ))}
        </div>
        <p className={styles.note}>
          Neutral, Warning and Stopped are identical in the design — no amber exists.
        </p>
      </section>

      <section className={styles.block}>
        <h2>Fields — 16:62 / 17:57 / 18:81</h2>
        <div className={styles.grid}>
          <TextField label="Default" value={text} onChange={(e) => setText(e.target.value)} hint="Helpful context" />
          <TextField label="Error" defaultValue="not-an-email" error="Enter a valid email address." />
          <TextField label="Disabled" defaultValue="Locked" disabled hint="Helpful context" />
          <SelectField label="Select" defaultValue="Editor" hint="Focus flips the chevron">
            <option>Viewer</option>
            <option>Editor</option>
            <option>Admin</option>
          </SelectField>
          <SelectField label="Select — error" defaultValue="Viewer" error="Pick a role with invite rights.">
            <option>Viewer</option>
            <option>Admin</option>
          </SelectField>
          <TextAreaField label="Textarea" placeholder="Add a note…" maxLength={500} defaultValue="" hint="Optional" />
        </div>
      </section>

      <section className={styles.block}>
        <h2>Toggle — 18:98</h2>
        <div className={styles.row}>
          <Toggle label="Off" checked={false} onChange={() => {}} />
          <Toggle label="On" checked={on} onChange={(e) => setOn(e.target.checked)} />
          <Toggle label="Disabled off" disabled checked={false} onChange={() => {}} />
          <Toggle label="Disabled on" disabled checked onChange={() => {}} />
        </div>
      </section>

      <section className={styles.block}>
        <h2>Tooltip — 19:52</h2>
        <div className={styles.rowWide}>
          {(["top", "right", "bottom", "left"] as const).map((p) => (
            <Tooltip key={p} placement={p} content={`Helpful label (${p})`}>
              <button type="button" className={styles.tipTarget}>
                <Icon name="info" size={16} /> {p}
              </button>
            </Tooltip>
          ))}
        </div>
      </section>

      <section className={styles.block}>
        <h2>Sheet — 20:112 &amp; Resizable Panel — 21:56</h2>
        <div className={styles.surfaces}>
          <Sheet
            title="Review phases"
            description="Check evidence before sending."
            footer={<Button variant="primary">Continue</Button>}
          >
            {Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className={styles.sheetRow}>
                Phase item {i + 1}
              </div>
            ))}
          </Sheet>
          <ResizablePanel title="Panel title" description="Supporting context stays visible here.">
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className={styles.sheetRow}>
                Content placeholder {i + 1}
              </div>
            ))}
          </ResizablePanel>
        </div>
        <p className={styles.note}>Scroll the sheet — the header separates itself. Drag the panel handle.</p>
      </section>
    </div>
  );
}
