import { describe, expect, it } from "vitest";

import { toBlocks } from "./previewModel";

describe("toBlocks", () => {
  it("gives a field and the cell it fills the same number", () => {
    const { fields, cells } = toBlocks({
      emailCount: 2,
      email: { From: "a@example.test", Subject: "Invoice 7", snippet: "Total 5" },
      columns: [
        { name: "Subject", source: "Subject", value: "Invoice 7" },
        { name: "Note", source: null, value: "" },
        { name: "From", source: "From", value: "a@example.test" },
      ],
    });
    expect(cells.map((c) => c.mark)).toEqual([1, null, 3]);
    expect(fields.map((f) => [f.name, f.marks])).toEqual([
      ["From", [3]],
      ["Subject", [1]],
      ["In the text", []],
    ]);
  });
});
