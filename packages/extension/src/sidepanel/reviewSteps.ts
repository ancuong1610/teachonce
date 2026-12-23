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

/** Screenshots the user put in a step other than the one their time falls in: id → step id. */
export type Moved = Record<string, string>;

export function assignSteps<T extends CaptureMarker>(
  captures: T[],
  steps: PhaseMarker[],
  moved: Moved = {},
): T[] {
  return captures.map((c) => {
    const chosen = moved[c.id];
    const phaseId =
      chosen && steps.some((s) => s.id === chosen)
        ? chosen
        : steps[stepIndexAt(steps, c.at)].id;
    return { ...c, phaseId };
  });
}

/**
 * Move the step boundary so that `captureId` falls in `target`. Moving later takes
 * what was done since the previous screenshot; moving earlier what led up to it.
 */
function moveBoundary(
  steps: PhaseMarker[],
  captures: CaptureMarker[],
  captureId: string,
  target: number,
): PhaseMarker[] {
  const moved = captures.find((c) => c.id === captureId);
  if (!moved) return steps;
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
 * Move one screenshot to another step, and no other. Where moving the step
 * boundary does that, what was done around the picture goes with it. Where the
 * boundary would drag other pictures along, only this picture changes step: the
 * recording stays valid, since a screenshot just names the step it belongs to.
 */
export function moveShot(
  steps: PhaseMarker[],
  captures: CaptureMarker[],
  moved: Moved,
  captureId: string,
  target: number,
): { steps: PhaseMarker[]; moved: Moved } {
  const unchanged = { steps, moved };
  if (!steps[target]) return unchanged;
  const before = assignSteps(captures, steps, moved);
  const shot = before.find((c) => c.id === captureId);
  if (!shot || shot.phaseId === steps[target].id) return unchanged;

  const { [captureId]: _own, ...rest } = moved;
  /* Past a neighbour, moving boundaries would carry the clicks of the steps between. */
  const near = Math.abs(target - stepIndexAt(steps, shot.at)) <= 1;
  const nextSteps = near ? moveBoundary(steps, captures, captureId, target) : steps;
  const onlyThisOne = assignSteps(captures, nextSteps, rest).every(
    (c, i) => c.phaseId === (c.id === captureId ? steps[target].id : before[i].phaseId),
  );
  return near && onlyThisOne
    ? { steps: nextSteps, moved: rest }
    : { steps, moved: { ...rest, [captureId]: steps[target].id } };
}

/** A removed step hands the screenshots moved into it to its neighbour. */
export function remapMoved(steps: PhaseMarker[], moved: Moved, removed: number): Moved {
  const from = steps[removed]?.id;
  const to = steps[removed === 0 ? 1 : removed - 1]?.id;
  if (!from || !to) return moved;
  return Object.fromEntries(
    Object.entries(moved).map(([id, step]) => [id, step === from ? to : step]),
  );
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
export function eventsForSteps(
  events: unknown[],
  steps: PhaseMarker[],
  moved: Moved = {},
): unknown[] {
  return events.flatMap((ev) => {
    const e = ev as { timestamp?: unknown; data?: { tag?: unknown; payload?: object } };
    if (e?.data?.tag === "teachonce-phase-cut") return [];
    if (e?.data?.tag === "teachonce-capture" && typeof e.timestamp === "number") {
      const id = (e.data.payload as { id?: string } | undefined)?.id;
      const chosen = id ? moved[id] : undefined;
      const phaseId =
        chosen && steps.some((s) => s.id === chosen)
          ? chosen
          : steps[stepIndexAt(steps, e.timestamp)].id;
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
