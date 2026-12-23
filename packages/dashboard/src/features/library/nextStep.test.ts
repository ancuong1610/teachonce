import { describe, expect, it } from "vitest";

import { nextStep } from "./nextStep";

describe("nextStep", () => {
  it("walks check, try, approve in order", () => {
    expect(nextStep("needs_answers").progress).toEqual({ done: 0, current: 0 });
    expect(nextStep("ready").progress).toEqual({ done: 1, current: 1 });
    expect(nextStep("tested", "succeeded").progress).toEqual({ done: 2, current: 2 });
    expect(nextStep("approved").progress).toEqual({ done: 3, current: null });
  });

  it("never offers approval after a test that did not work", () => {
    const failed = nextStep("tested", "failed");
    expect(failed.progress?.current).toBe(1);
    expect(failed.action).not.toMatch(/approve/i);
    expect(nextStep("tested", null)).toEqual(failed);
  });

  it("asks nothing of the person while TeachOnce is working", () => {
    expect(nextStep("drafting").needsYou).toBe(false);
    expect(nextStep("testing").needsYou).toBe(false);
  });

  it("drops the stages for a workflow that stopped", () => {
    expect(nextStep("failed").progress).toBeNull();
  });
});
