import type { CaptureMarker, PhaseMarker } from "@teachonce/shared";
import { describe, expect, it } from "vitest";

import {
  addStep,
  assignSteps,
  dropActions,
  eventsForSteps,
  moveCapture,
  moveCaptures,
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
  it("splits a forgotten cut: add a step, move the first picture that belongs to it", () => {
    const steps = addStep([step("a", 0)], 0, "b", 100);
    expect(where(steps)).toBe("aaaa");
    const moved = moveCapture(steps, shots, "3", 1);
    expect(where(moved)).toBe("aabb");
    // what was done after picture 2 led to picture 3, so it goes with it
    expect(moved[1].at).toBe(21);
  });

  it("moving earlier takes the picture and everything before it", () => {
    const steps = [step("a", 0), step("b", 15)];
    expect(where(moveCapture(steps, shots, "3", 0))).toBe("aaab");
  });

  it("moves across an empty step and keeps start times in order", () => {
    const steps = addStep([step("a", 0), step("b", 25)], 0, "n", 100);
    expect(where(steps)).toBe("aabb");
    expect(where(moveCapture(steps, shots, "2", 1))).toBe("anbb");
    const back = moveCapture(steps, shots, "3", 1);
    expect(where(back)).toBe("aanb");
    for (const s of [back, moveCapture(steps, shots, "1", 2)]) {
      expect(s.map((p) => p.at)).toEqual([...s.map((p) => p.at)].sort((x, y) => x - y));
    }
  });

  it("moves several ticked pictures, taking what lies between with them", () => {
    const steps = [step("a", 0), step("b", 100)];
    expect(where(moveCaptures(steps, shots, ["4", "2"], 1))).toBe("abbb");
    expect(where(moveCaptures([step("a", 0), step("b", 5)], shots, ["1", "3"], 0))).toBe("aaab");
    // from both sides into the middle step
    const three = [step("a", 0), step("b", 15), step("c", 35)];
    expect(where(moveCaptures(three, shots, ["1", "4"], 1))).toBe("bbbb");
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
