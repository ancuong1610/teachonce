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
  RunStatus,
  WorkflowRow,
  TriggerSchedule,
  PhaseStep,
  PhaseTimeline,
  RecentRunRow,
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

const TIMELINE = [
  { id: "p1", step: "1", label: "Open member list", supportingText: "People page" },
  { id: "p2", step: "2", label: "Open invite form", supportingText: "Add member" },
  { id: "p3", step: "3", label: "Enter details", supportingText: "Name and role" },
  { id: "p4", step: "4", label: "Send invitation", supportingText: "Email invite" },
];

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

      <section className={styles.block}>
        <h2>Run Status — 44:145</h2>
        <div className={styles.evidence}>
          <RunStatus state="running" />
          <RunStatus state="completed" />
          <RunStatus state="stopped" />
          <RunStatus state="failed" />
          <RunStatus state="draft" />
        </div>
        <p className={styles.note}>
          Dot plus label in every state, so meaning never rests on colour. Draft is the only
          outlined one.
        </p>
      </section>

      <section className={styles.block}>
        <h2>Workflow Row — 45:235</h2>
        <div className={styles.rows}>
          <WorkflowRow
            title="Add a new team member"
            description="Open the member list, enter details, and send an invitation."
            icon="user-plus"
            state="running"
            triggerLabel="Daily · 09:00"
            lastRunLabel="Today, 09:00"
            successRate={98}
          />
          <WorkflowRow
            title="Weekly revenue rollup"
            description="Pull the sheet, deduplicate rows, and post the summary."
            icon="table"
            state="running"
            triggerLabel="Mon · 08:00"
            lastRunLabel="Yesterday, 08:00"
            successRate={100}
            selected
          />
          <WorkflowRow
            title="Invoice reminder"
            description="Check overdue invoices and email the owner."
            icon="mail"
            state="stopped"
            triggerLabel="Daily · 17:30"
            lastRunLabel="30 Aug, 17:30"
            successRate={94}
          />
          <WorkflowRow
            title="Support triage"
            description="Sort new tickets by topic before the morning stand-up."
            icon="bot"
            state="running"
            triggerLabel="Daily · 07:45"
            lastRunLabel="Never"
            successRate={0}
            disabled
          />
        </div>
        <p className={styles.note}>
          Hover the first row for the shadow. Stopped is not a row variant: the frame draws it
          exactly like Default and only the pill changes. The disabled row shows Draft.
        </p>
      </section>

      <section className={styles.block}>
        <h2>Trigger Schedule — 43:170</h2>
        <div className={styles.evidence}>
          <TriggerSchedule value="Daily · 09:00" />
          <TriggerSchedule />
          <TriggerSchedule value="Daily · 09:00" disabled />
        </div>
        <p className={styles.note}>
          Hover and Focus are CSS. Unset is drawn identically to Default, so the absence of a
          value is what tells them apart.
        </p>
      </section>

      <section className={styles.block}>
        <h2>Phase Step — 50:164</h2>
        <div className={styles.evidence}>
          <PhaseStep step="1" label="Open member list" supportingText="People page" state="completed" />
          <PhaseStep step="2" label="Open invite form" supportingText="Add member" state="active" />
          <PhaseStep step="3" label="Enter details" supportingText="Name and role" state="upcoming" />
          <PhaseStep step="4" label="Send invitation" supportingText="Email invite" state="failed" />
        </div>
        <p className={styles.note}>Ring, marker and label all carry the state, never colour alone.</p>
      </section>

      <section className={styles.block}>
        <h2>Phase Timeline — 51:239</h2>
        <div className={styles.rows}>
          <PhaseTimeline
            phases={TIMELINE.map((p, i) => ({ ...p, state: i === 0 ? "completed" : i === 1 ? "active" : "upcoming" }))}
            summary="Running · Step 2 of 4 · Opening invite form"
            onNext={() => undefined}
          />
          <PhaseTimeline
            phases={TIMELINE.map((p) => ({ ...p, state: "completed" as const }))}
            summary="Completed successfully · 4 of 4 phases"
            summaryTone="success"
            onNext={() => undefined}
          />
          <PhaseTimeline
            phases={TIMELINE.map((p, i) => ({ ...p, state: i === 0 ? "completed" : "upcoming" }))}
            summary="Stopped · Last completed phase 1"
            onNext={() => undefined}
          />
        </div>
        <p className={styles.note}>
          Replaces HorizontalStepper, which came from an older reference. The library screen now
          uses this.
        </p>
      </section>

      <section className={styles.block}>
        <h2>Recent Run Row — 52:236</h2>
        <div className={styles.rows}>
          <RecentRunRow
            state="completed"
            timestamp="Today, 09:00"
            message="Completed successfully"
            duration="2m 14s"
            actionLabel="View evidence"
          />
          <RecentRunRow
            state="running"
            timestamp="Today, 09:02"
            message="Opening the invite form"
            duration="0m 41s"
            actionLabel="Watch live"
          />
          <RecentRunRow
            state="failed"
            timestamp="Yesterday, 09:00"
            message="The invite form did not load"
            duration="1m 02s"
            actionLabel="Open logs"
          />
        </div>
        <p className={styles.note}>
          Every frame previews the same "Completed successfully" string, Failed included. All four
          text slots are props; none of the copy comes from the state.
        </p>
      </section>
    </div>
  );
}
