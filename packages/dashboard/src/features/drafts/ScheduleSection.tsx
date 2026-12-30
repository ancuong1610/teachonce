import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";

import { Icon } from "@teachonce/shared";

import { Button, Surface, Toggle } from "@/components/ui";
import fieldStyles from "@/components/ui/Field.module.css";

import { needsTurnOn, refusalText } from "./activation";
import { ApiError } from "./api";
import { Spinner } from "./DraftPage";
import styles from "./Drafts.module.css";
import { getSchedule, saveSchedule } from "./runsApi";

const DEFAULT_TIME = "07:00";

function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function formatNextRun(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(date);
  } catch {
    return date.toLocaleString();
  }
}

type ViewState = "loading" | "ready" | "error" | "hidden";

export interface ScheduleSectionProps {
  /** Set when "Set time" was pressed elsewhere: bring the time into view. */
  ask?: number;
  onAsked?: () => void;
  draftId: string;
  revision: number;
  onConflict?: () => void;
  onRefused?: (code: string, app: string | null) => void;
  /** Not turned on: show this only so a daily run already on can be switched off. */
  onlyIfOn?: boolean;
}

export function ScheduleSection({ draftId, revision, onConflict, onRefused, onlyIfOn, ask, onAsked }: ScheduleSectionProps) {
  const timeId = useId();
  const timezone = browserTimezone();

  const [view, setView] = useState<ViewState>("loading");
  const [enabled, setEnabled] = useState(false);
  const [time, setTime] = useState(DEFAULT_TIME);
  const [savedEnabled, setSavedEnabled] = useState(false);
  const [savedTime, setSavedTime] = useState(DEFAULT_TIME);
  const [nextRunAt, setNextRunAt] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const busyRef = useRef(false);
  const currentDraftRef = useRef(draftId);
  currentDraftRef.current = draftId;

  const load = useCallback(async () => {
    const id = draftId;
    setView("loading");
    setLoadError(null);
    setSaveError(null);
    setSavedNotice(null);
    try {
      const data = await getSchedule(id);
      if (currentDraftRef.current !== id) return;
      const nextEnabled = Boolean(data.enabled);
      const nextTime = data.time || DEFAULT_TIME;
      setEnabled(nextEnabled);
      setTime(nextTime);
      setSavedEnabled(nextEnabled);
      setSavedTime(nextTime);
      setNextRunAt(data.nextRunAt ?? null);
      setView("ready");
    } catch (e) {
      if (currentDraftRef.current !== id) return;
      if (e instanceof ApiError && e.kind === "http" && e.status === 404) {
        setView("hidden");
        return;
      }
      setLoadError("Could not load the schedule right now.");
      setView("error");
    }
  }, [draftId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!ask || view !== "ready") return;
    const input = document.getElementById(timeId);
    input?.scrollIntoView?.({ block: "center" });
    input?.focus();
    onAsked?.();
  }, [ask, view, timeId]);

  const isDirty = enabled !== savedEnabled || (time || DEFAULT_TIME) !== savedTime;

  if (view === "hidden") return null;
  if (onlyIfOn && (view === "loading" || (view === "ready" && !savedEnabled && !savedNotice))) {
    return null;
  }

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    if (busyRef.current) return;
    const id = draftId;
    busyRef.current = true;
    setSaving(true);
    setSaveError(null);
    setSavedNotice(null);
    try {
      const saved = await saveSchedule(id, {
        revision,
        enabled,
        time: time || DEFAULT_TIME,
        timezone,
      });
      window.dispatchEvent(new Event("teachonce:drafts-changed"));
      if (currentDraftRef.current !== id) return;
      const nextEnabled = Boolean(saved.enabled);
      const nextTime = saved.time || DEFAULT_TIME;
      setEnabled(nextEnabled);
      setTime(nextTime);
      setSavedEnabled(nextEnabled);
      setSavedTime(nextTime);
      setNextRunAt(saved.nextRunAt ?? null);
      setSavedNotice("Schedule saved.");
    } catch (err) {
      if (currentDraftRef.current !== id) return;
      if (err instanceof ApiError && err.kind === "http" && err.status === 404) {
        setView("hidden");
        return;
      }
      if (err instanceof ApiError && err.code && needsTurnOn(err.code) && onRefused) {
        onRefused(err.code, err.app);
      } else if (err instanceof ApiError && err.kind === "http" && err.status === 409) {
        onConflict?.();
        setSaveError(
          refusalText(err.code) ?? "This workflow changed in the meantime. Please check it and try again.",
        );
      } else if (err instanceof ApiError && err.kind === "http" && err.status === 503) {
        setSaveError(
          err.code === "run_not_configured"
            ? "Scheduling is not set up on TeachOnce yet. Nothing was changed."
            : "TeachOnce cannot reach its storage right now. Please try again in a moment.",
        );
      } else if (err instanceof ApiError && err.kind === "network") {
        setSaveError(
          "TeachOnce isn't responding, so we can't tell if the schedule was saved. Please try again.",
        );
      } else {
        setSaveError("Could not save the schedule. Nothing was changed.");
      }
    } finally {
      busyRef.current = false;
      setSaving(false);
    }
  };

  return (
    <section aria-labelledby="schedule-h" className={styles.section}>
      <h2 id="schedule-h" className={styles.h2}>
        Every day at
      </h2>
      <Surface padding="lg" className={styles.card}>
        {view === "loading" && (
          <p className={styles.working}>
            <Spinner />
            Just a moment.
          </p>
        )}
        {view === "error" && (
          <>
            <p role="alert" className={styles.problem}>
              <Icon name="info" size={16} />
              <span>{loadError}</span>
            </p>
            <div className={styles.actions}>
              <Button type="button" variant="secondary" size="md" onClick={() => void load()}>
                Try again
              </Button>
            </div>
          </>
        )}
        {view === "ready" && (
          <form onSubmit={(e) => void handleSave(e)} className={styles.scheduleForm}>
            {saveError && (
              <p role="alert" className={styles.problem}>
                <Icon name="info" size={16} />
                <span>{saveError}</span>
              </p>
            )}
            {savedNotice && (
              <p role="status" className={styles.note}>
                <Icon name="check-circle" size={16} />
                <span>{savedNotice}</span>
              </p>
            )}
            <div className={styles.scheduleRow}>
              <Toggle
                label={enabled ? "On" : "Off"}
                checked={enabled}
                disabled={saving}
                onChange={(e) => {
                  setEnabled(e.target.checked);
                  if (savedNotice) setSavedNotice(null);
                }}
              />
              <div className={styles.timeField}>
                <label htmlFor={timeId} className={styles.srOnly}>
                  Time
                </label>
                <input
                  id={timeId}
                  type="time"
                  className={`${fieldStyles.control} ${styles.timeInput}`}
                  value={time}
                  disabled={saving}
                  onChange={(e) => {
                    setTime(e.target.value);
                    if (savedNotice) setSavedNotice(null);
                  }}
                />
              </div>
              <span className={styles.timezone}>{timezone}</span>
            </div>
            {isDirty && (
              <p role="status" className={styles.note}>
                <Icon name="info" size={16} />
                <span>Not saved yet</span>
              </p>
            )}
            {nextRunAt && !isDirty && (
              <p className={styles.rows}>
                Next run: <strong>{formatNextRun(nextRunAt)}</strong>
              </p>
            )}
            <p className={styles.body}>Runs only while TeachOnce is switched on on this computer.</p>
            <div className={styles.actions}>
              <Button type="submit" variant="secondary" size="lg" disabled={saving}>
                {saving ? "Saving..." : "Save"}
              </Button>
            </div>
          </form>
        )}
      </Surface>
    </section>
  );
}
