import { describe, expect, it, vi } from "vitest";
import {
  OUTSIDE_CONTROL_ID,
  RRWEB_EVENT_CUSTOM,
  RRWEB_EVENT_FULL_SNAPSHOT,
  RRWEB_EVENT_INCREMENTAL,
  RRWEB_EVENT_META,
  RRWEB_INC_INPUT,
  RRWEB_INC_MOUSE_INTERACTION,
  RRWEB_INC_MUTATION,
  RRWEB_INC_VIEWPORT_RESIZE,
  RRWEB_MOUSE_CLICK,
  RRWEB_NODE_DOCUMENT,
  RRWEB_NODE_ELEMENT,
  RRWEB_NODE_TEXT,
  aspectRatiosMatch,
  cleanRecordedSession,
  extractCleanedRecording,
  findViewportAtTimestamp,
  isPasswordInput,
  maskInputFn,
  toOrigin,
  type RecordedSession,
} from "@teachonce/shared";

function baseSession(events: unknown[]): RecordedSession {
  return {
    id: "sess-flat",
    version: "1.0",
    workflowName: "My invoice workflow",
    href: "https://mail.example.com/inbox?token=secret123#msg-1",
    startedAt: 1000,
    endedAt: 5000,
    events,
    phases: [
      { id: "p1", at: 1000, title: "User typed phase 1" },
      { id: "p2", at: 3000, title: "User typed phase 2" },
    ],
    captures: [
      {
        id: "c1",
        at: 2000,
        phaseId: "p1",
        thumb: "data:image/jpeg;base64,AAAA",
      },
    ],
    privacy: {
      maskAllInputs: true,
      maskTextClass: "rr-mask",
      blockClass: "rr-block",
      ignoreClass: "rr-ignore",
      collectFonts: false,
    },
  };
}

describe("flat interacted-controls redaction (A)", () => {
  it("reduces URLs to origin only", () => {
    expect(toOrigin("https://mail.example.com/inbox?token=abc#hash")).toBe(
      "https://mail.example.com",
    );
    expect(toOrigin("not-a-url")).toBe("");
  });

  it("drops page tree, mutations, coordinates, and non-teachonce custom events", () => {
    const events = [
      {
        type: RRWEB_EVENT_META,
        timestamp: 1000,
        data: { href: "https://app.example.com/path?secret=1", width: 1280, height: 720 },
      },
      {
        type: RRWEB_EVENT_FULL_SNAPSHOT,
        timestamp: 1000,
        data: {
          node: {
            id: 1,
            type: RRWEB_NODE_DOCUMENT,
            childNodes: [
              {
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "div",
                attributes: { class: "page-shell" },
                childNodes: [
                  {
                    id: 3,
                    type: RRWEB_NODE_ELEMENT,
                    tagName: "button",
                    attributes: { type: "button" },
                    childNodes: [{ id: 4, type: RRWEB_NODE_TEXT, textContent: "Export" }],
                  },
                ],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: 1, positions: [] } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: 3, id: 1, x: 0, y: 50 } },
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 1300,
        data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 4, x: 50, y: 60 },
      },
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 1350,
        data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2, x: 10, y: 10 },
      },
      {
        type: RRWEB_EVENT_CUSTOM,
        timestamp: 1400,
        data: { tag: "other-event", payload: { secret: "NEVER" } },
      },
      {
        type: RRWEB_EVENT_CUSTOM,
        timestamp: 1500,
        data: { tag: "teachonce-phase-cut", payload: { id: "p2", phaseId: "p1", title: "Next step", extra: "DROP" } },
      },
      {
        type: RRWEB_EVENT_CUSTOM,
        timestamp: 1600,
        data: { tag: "teachonce-capture", payload: { id: "c1", phaseId: "p1", title: "DROP_TITLE" } },
      },
    ];

    const { events: out, labels } = extractCleanedRecording(events);
    const json = JSON.stringify(out);
    expect(json).not.toContain("page-shell");
    expect(json).not.toContain("NEVER");
    expect(json).not.toContain("DROP");
    expect(json).not.toContain("DROP_TITLE");
    expect(labels).toEqual(["Export"]);

    expect(out[0]).toEqual({
      type: RRWEB_EVENT_META,
      timestamp: 1000,
      data: { href: "https://app.example.com", width: 1280, height: 720 },
    });
    expect(out[1]).toEqual({
      type: RRWEB_EVENT_FULL_SNAPSHOT,
      timestamp: 1000,
      data: {
        node: {
          id: 1,
          type: RRWEB_NODE_DOCUMENT,
          childNodes: [
            {
              id: 3,
              type: RRWEB_NODE_ELEMENT,
              tagName: "button",
              attributes: { type: "button", "aria-label": "Export" },
              childNodes: [],
            },
          ],
        },
      },
    });
    // Click inside button has control id, no coordinates
    expect(out[2]).toEqual({
      type: RRWEB_EVENT_INCREMENTAL,
      timestamp: 1300,
      data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 3 },
    });
    // Click outside any control uses sentinel id not in snapshot
    expect(out[3]).toEqual({
      type: RRWEB_EVENT_INCREMENTAL,
      timestamp: 1350,
      data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: OUTSIDE_CONTROL_ID },
    });
    expect(out[4]).toEqual({
      type: RRWEB_EVENT_CUSTOM,
      timestamp: 1500,
      data: { tag: "teachonce-phase-cut", payload: { id: "p2", phaseId: "p1", title: "Next step" } },
    });
    expect(out[5]).toEqual({
      type: RRWEB_EVENT_CUSTOM,
      timestamp: 1600,
      data: { tag: "teachonce-capture", payload: { id: "c1", phaseId: "p1" } },
    });
  });

  it("never keeps labels for mail subject in link, option, gridcell, or aria-label", () => {
    const secrets = [
      "SECRET_LINK_SUBJECT",
      "SECRET_LINK_ARIA",
      "SECRET_OPTION_SUBJECT",
      "SECRET_OPTION_ARIA",
      "SECRET_GRIDCELL_SUBJECT",
      "SECRET_GRIDCELL_ARIA",
    ];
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
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "a",
                attributes: { "aria-label": secrets[1] },
                childNodes: [{ id: 3, type: RRWEB_NODE_TEXT, textContent: secrets[0] }],
              },
              {
                id: 4,
                type: RRWEB_NODE_ELEMENT,
                tagName: "div",
                attributes: { role: "option", "aria-label": secrets[3] },
                childNodes: [{ id: 5, type: RRWEB_NODE_TEXT, textContent: secrets[2] }],
              },
              {
                id: 6,
                type: RRWEB_NODE_ELEMENT,
                tagName: "td",
                attributes: { role: "gridcell", "aria-label": secrets[5] },
                childNodes: [{ id: 7, type: RRWEB_NODE_TEXT, textContent: secrets[4] }],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 3 } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 5 } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1300, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 7 } },
    ];

    const output = extractCleanedRecording(events);
    const json = JSON.stringify(output);
    for (const secret of secrets) {
      expect(json).not.toContain(secret);
    }
    expect(output.labels).toEqual([]);
  });

  it("drops email body with links and text inside form (form is not a control)", () => {
    const emailSecret = "SECRET_EMAIL_BODY_LINK_TEXT";
    const formSecret = "SECRET_FORM_PRIVATE_TEXT";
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
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "div",
                childNodes: [
                  {
                    id: 3,
                    type: RRWEB_NODE_ELEMENT,
                    tagName: "a",
                    childNodes: [{ id: 4, type: RRWEB_NODE_TEXT, textContent: emailSecret }],
                  },
                ],
              },
              {
                id: 5,
                type: RRWEB_NODE_ELEMENT,
                tagName: "form",
                childNodes: [
                  { id: 6, type: RRWEB_NODE_TEXT, textContent: formSecret },
                ],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 4 } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 6 } },
    ];

    const output = extractCleanedRecording(events);
    const json = JSON.stringify(output);
    expect(json).not.toContain(emailSecret);
    expect(json).not.toContain(formSecret);
    expect(output.labels).toEqual([]);
  });

  it("gives no label to a button inside contenteditable", () => {
    const secret = "SECRET_BUTTON_IN_EDITABLE";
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
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "div",
                attributes: { contenteditable: "true" },
                childNodes: [
                  {
                    id: 3,
                    type: RRWEB_NODE_ELEMENT,
                    tagName: "button",
                    childNodes: [{ id: 4, type: RRWEB_NODE_TEXT, textContent: secret }],
                  },
                ],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 3 } },
    ];

    const output = extractCleanedRecording(events);
    expect(JSON.stringify(output)).not.toContain(secret);
    expect(output.labels).toEqual([]);
  });

  it("gives no label when a control becomes editable via attribute mutation", () => {
    const secret = "SECRET_BECAME_EDITABLE";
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
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "div",
                attributes: { role: "button" },
                childNodes: [{ id: 3, type: RRWEB_NODE_TEXT, textContent: secret }],
              },
            ],
          },
        },
      },
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 1100,
        data: {
          source: RRWEB_INC_MUTATION,
          attributes: [{ id: 2, attributes: { role: "textbox" } }],
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
    ];

    const output = extractCleanedRecording(events);
    expect(JSON.stringify(output)).not.toContain(secret);
    expect(output.labels).toEqual([]);
  });

  it("handles child-before-parent mutation adds", () => {
    const secret = "SECRET_CHILD_BEFORE_PARENT";
    const events = [
      {
        type: RRWEB_EVENT_FULL_SNAPSHOT,
        timestamp: 1000,
        data: { node: { id: 1, type: RRWEB_NODE_DOCUMENT, childNodes: [] } },
      },
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 1100,
        data: {
          source: RRWEB_INC_MUTATION,
          adds: [
            // Child text added BEFORE its parent link
            {
              parentId: 20,
              nextId: null,
              node: { id: 21, type: RRWEB_NODE_TEXT, textContent: secret },
            },
            {
              parentId: 1,
              nextId: null,
              node: { id: 20, type: RRWEB_NODE_ELEMENT, tagName: "a", childNodes: [] },
            },
          ],
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 21 } },
    ];

    const output = extractCleanedRecording(events);
    expect(JSON.stringify(output)).not.toContain(secret);
    expect(output.labels).toEqual([]);
  });

  it("respects nextId on mutation adds so button label words stay in order", () => {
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
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                childNodes: [{ id: 3, type: RRWEB_NODE_TEXT, textContent: "invoice" }],
              },
            ],
          },
        },
      },
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 1100,
        data: {
          source: RRWEB_INC_MUTATION,
          adds: [
            {
              parentId: 2,
              nextId: 5,
              node: { id: 4, type: RRWEB_NODE_TEXT, textContent: "Save" },
            },
            {
              parentId: 2,
              nextId: 3,
              node: { id: 5, type: RRWEB_NODE_TEXT, textContent: "draft" },
            },
          ],
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
    ];

    const output = extractCleanedRecording(events);
    expect(output.labels).toEqual(["Save draft invoice"]);
  });

  it("removes attributes when mutation attribute value is null", () => {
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
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                attributes: { "aria-label": "Old aria label" },
                childNodes: [{ id: 3, type: RRWEB_NODE_TEXT, textContent: "Submit" }],
              },
              {
                id: 4,
                type: RRWEB_NODE_ELEMENT,
                tagName: "div",
                attributes: { role: "button", "aria-label": "Removed role" },
                childNodes: [],
              },
            ],
          },
        },
      },
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 1100,
        data: {
          source: RRWEB_INC_MUTATION,
          attributes: [
            { id: 2, attributes: { "aria-label": null } },
            { id: 4, attributes: { role: null } },
          ],
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1250, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 4 } },
    ];

    const output = extractCleanedRecording(events);
    expect(output.labels).toEqual(["Submit"]);
    expect(JSON.stringify(output)).not.toContain("Old aria label");
    expect(JSON.stringify(output)).not.toContain("Removed role");
  });

  it("drops split button text whose total exceeds 80 characters", () => {
    const partA = "SECRET_OVER_80_PART_ONE_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA";
    const partB = "SECRET_OVER_80_PART_TWO_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB";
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
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                childNodes: [
                  { id: 3, type: RRWEB_NODE_ELEMENT, tagName: "span", childNodes: [{ id: 4, type: RRWEB_NODE_TEXT, textContent: partA }] },
                  { id: 5, type: RRWEB_NODE_ELEMENT, tagName: "span", childNodes: [{ id: 6, type: RRWEB_NODE_TEXT, textContent: partB }] },
                ],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
    ];

    const output = extractCleanedRecording(events);
    const json = JSON.stringify(output);
    expect(json).not.toContain(partA);
    expect(json).not.toContain(partB);
    expect(output.labels).toEqual([]);
  });

  it("isolates node ids across page changes (Meta/FullSnapshot)", () => {
    const page1Secret = "SECRET_PAGE_ONE_MAIL_SUBJECT";
    const events = [
      {
        type: RRWEB_EVENT_META,
        timestamp: 1000,
        data: { href: "https://mail.example.com/1?secret=a", width: 1280, height: 720 },
      },
      {
        type: RRWEB_EVENT_FULL_SNAPSHOT,
        timestamp: 1000,
        data: {
          node: {
            id: 1,
            type: RRWEB_NODE_DOCUMENT,
            childNodes: [
              {
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "a",
                childNodes: [{ id: 3, type: RRWEB_NODE_TEXT, textContent: page1Secret }],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      // New page reuses id 2 as a button
      {
        type: RRWEB_EVENT_META,
        timestamp: 2000,
        data: { href: "https://app.example.com/2?secret=b", width: 1280, height: 720 },
      },
      {
        type: RRWEB_EVENT_FULL_SNAPSHOT,
        timestamp: 2000,
        data: {
          node: {
            id: 1,
            type: RRWEB_NODE_DOCUMENT,
            childNodes: [
              {
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                childNodes: [{ id: 3, type: RRWEB_NODE_TEXT, textContent: "Save" }],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 2100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
    ];

    const output = extractCleanedRecording(events);
    expect(JSON.stringify(output)).not.toContain(page1Secret);
    expect(output.pages).toHaveLength(2);
    expect(output.labels).toEqual(["Save"]);
  });

  it("assigns a new id when the same control has a different label at different moments", () => {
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
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                childNodes: [{ id: 3, type: RRWEB_NODE_TEXT, textContent: "Start" }],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      {
        type: RRWEB_EVENT_INCREMENTAL,
        timestamp: 1200,
        data: { source: RRWEB_INC_MUTATION, texts: [{ id: 3, value: "Stop" }] },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1300, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
    ];

    const output = extractCleanedRecording(events);
    const snap = output.events[0] as { data: { node: { childNodes: Array<{ id: number; attributes: Record<string, string> }> } } };
    expect(snap.data.node.childNodes).toHaveLength(2);
    expect(snap.data.node.childNodes[0].attributes["aria-label"]).toBe("Start");
    expect(snap.data.node.childNodes[1].attributes["aria-label"]).toBe("Stop");
    expect(snap.data.node.childNodes[0].id).not.toBe(snap.data.node.childNodes[1].id);
  });

  it("deduplicates consecutive inputs on one control and drops password inputs", () => {
    const events = [
      {
        type: RRWEB_EVENT_FULL_SNAPSHOT,
        timestamp: 1000,
        data: {
          node: {
            id: 1,
            type: RRWEB_NODE_DOCUMENT,
            childNodes: [
              { id: 2, type: RRWEB_NODE_ELEMENT, tagName: "input", attributes: { type: "text", "aria-label": "Search" }, childNodes: [] },
              { id: 3, type: RRWEB_NODE_ELEMENT, tagName: "input", attributes: { type: "password", "aria-label": "Password" }, childNodes: [] },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_INPUT, id: 2, text: "a" } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1150, data: { source: RRWEB_INC_INPUT, id: 2, text: "ab" } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: RRWEB_INC_INPUT, id: 3, text: "secret!" } },
    ];

    const output = extractCleanedRecording(events);
    const json = JSON.stringify(output);
    expect(json).not.toContain("secret!");
    expect(output.events).toHaveLength(2); // snapshot + 1 deduplicated input
    expect(output.events[1]).toEqual({
      type: RRWEB_EVENT_INCREMENTAL,
      timestamp: 1100,
      data: { source: RRWEB_INC_INPUT, id: 2, text: "" },
    });
  });

  it("accounts for ViewportResize events and checks aspect ratios", () => {
    const events = [
      { type: RRWEB_EVENT_META, timestamp: 1000, data: { href: "https://a.test", width: 1280, height: 720 } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1500, data: { source: RRWEB_INC_VIEWPORT_RESIZE, width: 1000, height: 800 } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 2500, data: { source: RRWEB_INC_VIEWPORT_RESIZE, width: 800, height: 600 } },
    ];
    expect(findViewportAtTimestamp(events, 1200)).toEqual({ width: 1280, height: 720 });
    expect(findViewportAtTimestamp(events, 2000)).toEqual({ width: 1000, height: 800 });
    expect(aspectRatiosMatch(2000, 1600, { width: 1000, height: 800 })).toBe(true);
    expect(aspectRatiosMatch(1280, 720, { width: 1000, height: 800 })).toBe(false);
  });

  it("drops ALL labels of a page when inspection fails, keeping user-typed titles intact", async () => {
    const session = baseSession([
      { type: RRWEB_EVENT_META, timestamp: 1000, data: { href: "https://mail.example.com/a?b=c", width: 1280, height: 720 } },
      {
        type: RRWEB_EVENT_FULL_SNAPSHOT,
        timestamp: 1000,
        data: {
          node: {
            id: 1,
            type: RRWEB_NODE_DOCUMENT,
            childNodes: [
              {
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                attributes: { "aria-label": "Approve invoice" },
                childNodes: [{ id: 3, type: RRWEB_NODE_TEXT, textContent: "Approve" }],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1500, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
    ]);

    const cleaned = await cleanRecordedSession(
      session,
      { c1: [{ id: "m1", x: 0.1, y: 0.1, w: 0.2, h: 0.2 }] },
      { taskDescription: "Test task", reviewedAt: 9999 },
      {
        processImage: vi.fn(async () => "data:image/jpeg;base64,JPEG"),
        getImageSize: vi.fn(async () => ({ width: 1280, height: 720 })),
        inspectMaskedControls: vi.fn(async () => {
          throw new Error("boom");
        }),
      },
    );

    const json = JSON.stringify(cleaned.events);
    expect(json).not.toContain("Approve invoice");
    expect(json).not.toContain("Approve");
    // User-typed workflowName and phase titles stay as typed.
    expect(cleaned.workflowName).toBe("My invoice workflow");
    expect(cleaned.phases[0].title).toBe("User typed phase 1");
    expect(cleaned.href).toBe("https://mail.example.com");
    expect(cleaned.captures[0].thumb).toBe("data:image/jpeg;base64,JPEG");
  });

  it("maskInputFn blanks password inputs completely", () => {
    const pw = {
      tagName: "INPUT",
      type: "password",
      getAttribute: () => "password",
      hasAttribute: () => false,
    } as unknown as HTMLElement;
    const text = {
      tagName: "INPUT",
      type: "text",
      getAttribute: () => "text",
      hasAttribute: () => false,
    } as unknown as HTMLElement;

    expect(isPasswordInput(pw)).toBe(true);
    expect(maskInputFn("secret123", pw)).toBe("");
    expect(isPasswordInput(text)).toBe(false);
    expect(maskInputFn("hello", text)).toBe("*****");
  });

  it("never emits descendant text from an element that is itself editable (aria-label only)", () => {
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
                id: 2,
                type: RRWEB_NODE_ELEMENT,
                tagName: "button",
                attributes: { contenteditable: "true" },
                childNodes: [{ id: 3, type: RRWEB_NODE_TEXT, textContent: "EDITABLE_BTN_SECRET_1" }],
              },
              {
                id: 4,
                type: RRWEB_NODE_ELEMENT,
                tagName: "div",
                attributes: { role: "button", contenteditable: "", "aria-label": "Safe editable label" },
                childNodes: [{ id: 5, type: RRWEB_NODE_TEXT, textContent: "EDITABLE_ROLE_SECRET_2" }],
              },
              {
                id: 6,
                type: RRWEB_NODE_ELEMENT,
                tagName: "span",
                attributes: { role: "tab", contenteditable: "plaintext-only" },
                childNodes: [{ id: 7, type: RRWEB_NODE_TEXT, textContent: "EDITABLE_TAB_SECRET_3" }],
              },
            ],
          },
        },
      },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 4 } },
      { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1300, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 6 } },
    ];

    const output = extractCleanedRecording(events);
    const json = JSON.stringify(output);
    expect(json).not.toContain("EDITABLE_BTN_SECRET_1");
    expect(json).not.toContain("EDITABLE_ROLE_SECRET_2");
    expect(json).not.toContain("EDITABLE_TAB_SECRET_3");
    expect(output.labels).toEqual(["Safe editable label"]);
  });
});
