import { describe, expect, it } from "vitest";

import {
  RRWEB_EVENT_FULL_SNAPSHOT,
  RRWEB_EVENT_INCREMENTAL,
  RRWEB_INC_MOUSE_INTERACTION,
  RRWEB_MOUSE_CLICK,
  RRWEB_NODE_DOCUMENT,
  RRWEB_NODE_ELEMENT,
  computeLabelsByPhaseFromExtracted,
} from "@teachonce/shared";

describe("computeLabelsByPhaseFromExtracted", () => {
  it("groups cleaned labels by phase, excludes filtered labels, and puts unattributable labels in otherLabels", () => {
    const events = [
      {
        type: RRWEB_EVENT_FULL_SNAPSHOT,
        timestamp: 1000,
        data: {
          node: {
            id: 1,
            type: RRWEB_NODE_DOCUMENT,
            childNodes: [
              {
                id: 10,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                attributes: { "aria-label": "Open inbox" },
                childNodes: [],
              },
              {
                id: 11,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                attributes: { "aria-label": "Masked secret" },
                childNodes: [],
              },
              {
                id: 12,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                attributes: { "aria-label": "Download PDF" },
                childNodes: [],
              },
            ],
          },
        },
      },
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 1200,
        data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 10 },
      },
      // Click before any phase started -> should land in otherLabels.
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 500,
        data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 10 },
      },
      // Masked control click -> filtered out because not in `labels`.
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 1500,
        data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 11 },
      },
      // Second phase click.
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 2500,
        data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 12 },
      },
    ];

    const res = computeLabelsByPhaseFromExtracted(
      events,
      ["Open inbox", "Download PDF", "Orphan label"],
      [
        { id: "p1", at: 1000 },
        { id: "p2", at: 2000 },
      ],
    );

    expect(res.byPhaseId.p1).toEqual(["Open inbox"]);
    expect(res.byPhaseId.p2).toEqual(["Download PDF"]);
    expect(res.byPhaseId.p1).not.toContain("Masked secret");
    expect(res.otherLabels).toContain("Open inbox");
    expect(res.otherLabels).toContain("Orphan label");
    expect(res.otherLabels).not.toContain("Masked secret");
  });
});
