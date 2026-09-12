import { useState } from "react";

import { Icon } from "@teachonce/shared";
import {
  Button,
  IconButton,
  ResizablePanel,
  EvidenceThumbnail,
  TestStepRow,
  CreateWorkflowSetup,
  EvidenceInspector,
  type CensorRegion,
  type InspectorMode,
  SelectField,
  Sheet,
  StatusPill,
  TextAreaField,
  TextField,
  Toggle,
  Tooltip,
} from "@/components/ui";
import { SAMPLE_CAPTURE } from "./sampleCapture";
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
  const [setupName, setSetupName] = useState("");
  const [setupGoal, setSetupGoal] = useState("");
  const [inspecting, setInspecting] = useState(false);
  const [regions, setRegions] = useState<CensorRegion[]>([
    { id: "seed", x: 0.326, y: 0.436, w: 0.204, h: 0.072 },
  ]);
  const [inspectorMode, setInspectorMode] = useState<InspectorMode>("editing");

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

      <section className={styles.block}>
        <h2>Evidence Thumbnail — 35:95</h2>
        <div className={styles.evidence}>
          <EvidenceThumbnail label="Member list, step 1" />
          <EvidenceThumbnail label="Invite form, step 2" selected />
          <EvidenceThumbnail label="Confirmation, step 3" redacted />
        </div>
        <p className={styles.note}>
          Hover the first for the inspection overlay. Default, Selected and Redacted are shown;
          Hover has no separate instance because it is CSS.
        </p>
      </section>

      <section className={styles.block}>
        <h2>Test Step Row — 75:225</h2>
        <div className={styles.evidence}>
          <TestStepRow step="1" title="Open member list" actionType="Navigate action" />
          <TestStepRow step="2" title="Open invite form" actionType="Click action" state="active" />
          <TestStepRow step="3" title="Fill the details" actionType="Type action" state="passed" />
          <TestStepRow step="4" title="Send the invitation" actionType="Click action" state="failed" />
        </div>
        <p className={styles.note}>
          The violet is page 04's own — nothing else in TeachOnce uses it. Logged for review.
        </p>
      </section>

      <section className={styles.block}>
        <h2>Create Workflow Setup — 170:501</h2>
        <div className={styles.evidence}>
          <CreateWorkflowSetup
            name={setupName}
            goal={setupGoal}
            onNameChange={setSetupName}
            onGoalChange={setSetupGoal}
            onCancel={() => {
              setSetupName("");
              setSetupGoal("");
            }}
            onStart={() => undefined}
          />
        </div>
        <p className={styles.note}>
          Empty 170:455 and Filled 170:478 are the same card: type in both fields and the
          primary action unlocks, per the component's own contract.
        </p>
      </section>

      <section className={styles.block}>
        <h2>Evidence Inspector — 133:436</h2>
        <Button
          variant="primary"
          onClick={() => {
            setInspectorMode("editing");
            setInspecting(true);
          }}
        >
          Open the inspector
        </Button>
        <p className={styles.note}>
          Drag across the capture to censor, grab a corner to resize, then Preview. Editing
           131:375 masks are translucent so you can see what you are covering; Preview 133:398
          masks are opaque, because that is what gets saved.
        </p>
        {inspecting && (
          <EvidenceInspector
            src={SAMPLE_CAPTURE}
            context="Phase 1 · Open member list"
            index={1}
            total={3}
            regions={regions}
            onRegionsChange={setRegions}
            mode={inspectorMode}
            onModeChange={setInspectorMode}
            onCancel={() => setInspecting(false)}
            onSave={() => setInspecting(false)}
            onClose={() => setInspecting(false)}
          />
        )}
      </section>
    </div>
  );
}
