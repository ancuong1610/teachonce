/**
 * Repairing steps after recording.
 *
 * A step is a stretch of time: it starts at `at` and owns everything recorded
 * until the next step starts. Editing steps only moves those start times, so
 * screenshots and actions can never end up in an order that did not happen.
 */
import type { CaptureMarker, PhaseMarker, RecordingStream } from "@teachonce/shared";

/** A stretch of time whose actions the user deleted: `from` up to, not including, `to`. */
export interface TimeRange {
  from: number;
  to: number;
}

/** The step owning a moment: the last one that has started by then. */
export function stepIndexAt(steps: PhaseMarker[], at: number): number {
  for (let i = steps.length - 1; i > 0; i--) if (steps[i].at <= at) return i;
  return 0;
}

export function assignSteps<T extends CaptureMarker>(captures: T[], steps: PhaseMarker[]): T[] {
  return captures.map((c) => ({ ...c, phaseId: steps[stepIndexAt(steps, c.at)].id }));
}

/**
 * Move a screenshot to another step. Moving later takes what was done since the
 * previous screenshot and everything after it in between; moving earlier takes
 * the screenshot and everything before it in between.
 */
export function moveCapture(
  steps: PhaseMarker[],
  captures: CaptureMarker[],
  captureId: string,
  target: number,
): PhaseMarker[] {
  const moved = captures.find((c) => c.id === captureId);
  if (!moved || target < 0 || target >= steps.length) return steps;
  const source = stepIndexAt(steps, moved.at);
  if (target === source) return steps;
  if (target > source) {
    const previous = Math.max(-1, ...captures.filter((c) => c.at < moved.at).map((c) => c.at));
    const start = Math.max(steps[source].at, previous + 1);
    return steps.map((s, i) => (i > source && i <= target ? { ...s, at: start } : s));
  }
  return steps.map((s, i) => (i > target && i <= source ? { ...s, at: moved.at + 1 } : s));
}

/**
 * Move several screenshots to one step. Each follows the rule of `moveCapture`,
 * so anything recorded between them and the target goes along.
 */
export function moveCaptures(
  steps: PhaseMarker[],
  captures: CaptureMarker[],
  captureIds: string[],
  target: number,
): PhaseMarker[] {
  return captureIds.reduce((s, id) => moveCapture(s, captures, id, target), steps);
}

/** Add an empty step after `index`. It fills up when screenshots are moved into it. */
export function addStep(
  steps: PhaseMarker[],
  index: number,
  id: string,
  endedAt: number,
): PhaseMarker[] {
  const at = steps[index + 1]?.at ?? Math.max(endedAt, steps[steps.length - 1]?.at ?? 0);
  const next = [...steps];
  next.splice(index + 1, 0, { id, at, title: "New step" });
  return next;
}

/** Remove a step; what was done in it joins the step before (or after, for the first). */
export function removeStep(steps: PhaseMarker[], index: number): PhaseMarker[] {
  if (steps.length < 2 || !steps[index]) return steps;
  const next = steps.filter((_, i) => i !== index);
  if (index === 0) next[0] = { ...next[0], at: steps[0].at };
  return next;
}

/**
 * Custom events once the steps were edited: the original step-cut markers would
 * contradict the new start times, so they go, and screenshot markers are relabelled.
 */
export function eventsForSteps(events: unknown[], steps: PhaseMarker[]): unknown[] {
  return events.flatMap((ev) => {
    const e = ev as { timestamp?: unknown; data?: { tag?: unknown; payload?: object } };
    if (e?.data?.tag === "teachonce-phase-cut") return [];
    if (e?.data?.tag === "teachonce-capture" && typeof e.timestamp === "number") {
      const phaseId = steps[stepIndexAt(steps, e.timestamp)].id;
      return [{ ...e, data: { ...e.data, payload: { ...e.data.payload, phaseId } } }];
    }
    return [ev];
  });
}

export function stepRange(steps: PhaseMarker[], index: number): TimeRange {
  return {
    from: index === 0 ? 0 : steps[index].at,
    to: steps[index + 1]?.at ?? Number.MAX_SAFE_INTEGER,
  };
}

/** When a click or typing happened; null for events that only describe the page. */
function actionTime(ev: unknown): number | null {
  const e = ev as { type?: unknown; timestamp?: unknown; data?: { source?: unknown } };
  const isAction = e?.type === 3 && (e.data?.source === 2 || e.data?.source === 5);
  return isAction && typeof e.timestamp === "number" ? e.timestamp : null;
}

/** Steps (by index) in which something was clicked or typed. */
export function stepsWithActions(steps: PhaseMarker[], streams: RecordingStream[]): Set<number> {
  const found = new Set<number>();
  for (const stream of streams) {
    for (const ev of stream.events) {
      const at = actionTime(ev);
      /* Of the mouse events only a click (type 2) is ever sent. */
      const { data } = ev as { data?: { source?: number; type?: number } };
      if (at !== null && (data?.source !== 2 || data.type === 2)) found.add(stepIndexAt(steps, at));
    }
  }
  return found;
}

/** Sites where something was still clicked or typed. */
export function originsWithActions(streams: RecordingStream[]): string[] {
  const used = streams.filter((s) => s.events.some((ev) => actionTime(ev) !== null));
  return [...new Set(used.map((s) => s.meta.topOrigin))];
}

/** The recording without the clicks and typing the user deleted. Page state stays. */
export function dropActions(streams: RecordingStream[], ranges: TimeRange[]): RecordingStream[] {
  if (ranges.length === 0) return streams;
  return streams.map((stream) => ({
    ...stream,
    events: stream.events.filter((ev) => {
      const at = actionTime(ev);
      return at === null || !ranges.some((r) => at >= r.from && at < r.to);
    }),
  }));
}
