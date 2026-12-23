import type { CaptureMarker, PhaseMarker } from "@teachonce/shared";
import { describe, expect, it } from "vitest";

import {
  addStep,
  assignSteps,
  dropActions,
  eventsForSteps,
  moveShot,
  remapMoved,
  removeStep,
  stepRange,
  stepsWithActions,
} from "./reviewSteps";

const step = (id: string, at: number): PhaseMarker => ({ id, at, title: id });
const shot = (id: string, at: number): CaptureMarker => ({ id, at, phaseId: "a", thumb: "" });
const shots = [shot("1", 10), shot("2", 20), shot("3", 30), shot("4", 40)];
const where = (steps: PhaseMarker[]) =>
  assignSteps(shots, steps).map((c) => c.phaseId).join("");

describe("repairing steps", () => {
  it("splits a forgotten cut: the last picture takes what led to it", () => {
    const steps = addStep([step("a", 0)], 0, "b", 100);
    expect(where(steps)).toBe("aaaa");
    const { steps: next, moved } = moveShot(steps, shots, {}, "4", 1);
    expect(where(next)).toBe("aaab");
    expect(next[1].at).toBe(31);
    expect(moved).toEqual({});
  });

  /* Regression: dragging one picture used to take its neighbour along. */
  it("moves only the grabbed picture, forward or back", () => {
    const steps = [step("a", 0), step("b", 15)];
    const ids = (s: PhaseMarker[], m: Record<string, string>) =>
      assignSteps(shots, s, m).map((c) => c.phaseId).join("");
    expect(ids(steps, {})).toBe("abbb");

    const back = moveShot(steps, shots, {}, "3", 0);
    expect(ids(back.steps, back.moved)).toBe("abab");
    expect(back.steps).toEqual(steps);

    const forth = moveShot(back.steps, shots, back.moved, "3", 1);
    expect(ids(forth.steps, forth.moved)).toBe("abbb");
    expect(forth.moved).toEqual({});

    const later = moveShot([step("a", 0), step("b", 35)], shots, {}, "2", 1);
    expect(ids(later.steps, later.moved)).toBe("abab");
  });

  /* Regression: the step between has clicks but no picture. */
  it("leaves the steps alone when the picture jumps over one", () => {
    const steps = [step("a", 0), step("b", 15), step("c", 35)];
    const two = shots.filter((c) => c.id === "1" || c.id === "4");
    const { steps: next, moved } = moveShot(steps, two, {}, "1", 2);
    expect(next).toEqual(steps);
    expect(moved).toEqual({ "1": "c" });
  });

  it("keeps the upload valid: ordered steps, every screenshot names one of them", () => {
    const steps = [step("a", 0), step("b", 15), step("c", 35)];
    const { steps: next, moved } = moveShot(steps, shots, {}, "4", 0);
    expect(next.map((s) => s.at)).toEqual([...next.map((s) => s.at)].sort((x, y) => x - y));
    for (const c of assignSteps(shots, next, moved)) {
      expect(next.map((s) => s.id)).toContain(c.phaseId);
    }
    const events = [{ timestamp: 40, data: { tag: "teachonce-capture", payload: { id: "4" } } }];
    expect(eventsForSteps(events, next, moved)).toMatchObject([
      { data: { payload: { phaseId: "a" } } },
    ]);
  });

  it("hands moved pictures to the neighbour when their step is removed", () => {
    const steps = [step("a", 0), step("b", 15), step("c", 35)];
    expect(remapMoved(steps, { "1": "b", "4": "a" }, 1)).toEqual({ "1": "a", "4": "a" });
    expect(remapMoved(steps, { "4": "a" }, 0)).toEqual({ "4": "b" });
  });

  it("removes an empty step", () => {
    const steps = [step("a", 0), step("b", 50)];
    expect(removeStep(steps, 0)).toEqual([step("b", 0)]);
    expect(removeStep([step("a", 0)], 0)).toHaveLength(1);
  });

  it("drops the old cut markers and relabels screenshot markers", () => {
    const events = [
      { timestamp: 15, data: { tag: "teachonce-phase-cut", payload: { id: "b" } } },
      { timestamp: 20, data: { tag: "teachonce-capture", payload: { id: "2", phaseId: "b" } } },
    ];
    expect(eventsForSteps(events, [step("a", 0), step("b", 25)])).toEqual([
      { timestamp: 20, data: { tag: "teachonce-capture", payload: { id: "2", phaseId: "a" } } },
    ]);
  });
});

describe("deleting a step with its contents", () => {
  const click = (timestamp: number) => ({ type: 3, timestamp, data: { source: 2, type: 2 } });
  const page = { type: 2, timestamp: 26, data: {} };
  const streams = [{ meta: {} as never, events: [click(10), page, click(30), click(60)] }];
  const steps = [step("a", 0), step("b", 25), step("c", 50)];

  it("drops only that step's clicks and typing, keeping page state", () => {
    const [kept] = dropActions(streams, [stepRange(steps, 1)]);
    expect(kept.events).toEqual([click(10), page, click(60)]);
    expect([...stepsWithActions(steps, [kept])]).toEqual([0, 2]);
  });

  it("covers everything before and after for the first and last step", () => {
    const [kept] = dropActions(streams, [stepRange(steps, 0), stepRange(steps, 2)]);
    expect(kept.events).toEqual([page, click(30)]);
  });
});
