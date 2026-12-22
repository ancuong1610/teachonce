import type { CaptureMarker, PhaseMarker } from "@teachonce/shared";
import { describe, expect, it } from "vitest";

import { addStep, assignSteps, eventsForSteps, moveCapture, removeStep } from "./reviewSteps";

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
