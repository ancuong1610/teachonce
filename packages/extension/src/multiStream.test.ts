import { describe, expect, it, vi } from "vitest";
import {
  OUTSIDE_CONTROL_ID,
  RRWEB_EVENT_CUSTOM,
  RRWEB_EVENT_FULL_SNAPSHOT,
  RRWEB_EVENT_INCREMENTAL,
  RRWEB_EVENT_META,
  RRWEB_INC_INPUT,
  RRWEB_INC_MOUSE_INTERACTION,
  RRWEB_MOUSE_CLICK,
  RRWEB_NODE_DOCUMENT,
  RRWEB_NODE_ELEMENT,
  RRWEB_NODE_TEXT,
  cleanMultiStreamSession,
  computeMultiStreamMaskDrops,
  extractCleanedMultiStreamRecording,
  type CaptureFrameMetadata,
  type RecordingStream,
} from "@teachonce/shared";

function makeDocSnapshot(timestamp: number, children: unknown[]) {
  return {
    type: RRWEB_EVENT_FULL_SNAPSHOT,
    timestamp,
    data: {
      node: {
        id: 1,
        type: RRWEB_NODE_DOCUMENT,
        childNodes: children,
      },
    },
  };
}

function makeButton(id: number, label: string) {
  return {
    id,
    type: RRWEB_NODE_ELEMENT,
    tagName: "button",
    attributes: { type: "button" },
    childNodes: [{ id: id + 100, type: RRWEB_NODE_TEXT, textContent: label }],
  };
}

describe("multi-stream cleaner and masking", () => {
  it("merges streams by time, emits Meta+Snapshot on switch, forces topOrigin for frames, and keeps ids globally unique", () => {
    const gmailStream: RecordingStream = {
      meta: {
        streamId: "s-gmail",
        tabId: 1,
        frameId: 0,
        topOrigin: "https://mail.example.test",
        host: "mail.example.test",
        interacted: true,
        startedAt: 1000,
      },
      events: [
        {
          type: RRWEB_EVENT_META,
          timestamp: 1000,
          data: { href: "https://mail.example.test/inbox?secret=1#msg-9", width: 1200, height: 800 },
        },
        makeDocSnapshot(1000, [
          makeButton(2, "Archive"),
          {
            id: 3,
            type: RRWEB_NODE_ELEMENT,
            tagName: "a",
            attributes: { href: "/secret" },
            childNodes: [{ id: 103, type: RRWEB_NODE_TEXT, textContent: "Invoice #999" }],
          },
        ]),
        {
          type: RRWEB_EVENT_INCREMENTAL,
          timestamp: 1100,
          data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2, x: 10, y: 10 },
        },
        {
          type: RRWEB_EVENT_INCREMENTAL,
          timestamp: 1200,
          data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 3, x: 15, y: 15 },
        },
        // Switch back to Gmail after Excel iframe
        {
          type: RRWEB_EVENT_INCREMENTAL,
          timestamp: 1800,
          data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2, x: 10, y: 10 },
        },
      ],
    };

    const excelFrameStream: RecordingStream = {
      meta: {
        streamId: "s-excel-frame",
        tabId: 2,
        frameId: 7,
        topOrigin: "https://excel-host.example.test",
        host: "excel-host.example.test",
        interacted: true,
        startedAt: 1050,
      },
      events: [
        {
          type: RRWEB_EVENT_META,
          timestamp: 1050,
          // Child frame reports its own origin, which MUST be replaced by topOrigin.
          data: { href: "https://iframe-cdn.other.test/grid?token=xyz", width: 900, height: 600 },
        },
        makeDocSnapshot(1050, [
          {
            id: 2,
            type: RRWEB_NODE_ELEMENT,
            tagName: "canvas",
            attributes: { id: "grid" },
            childNodes: [],
          },
          {
            id: 3,
            type: RRWEB_NODE_ELEMENT,
            tagName: "div",
            attributes: { contenteditable: "true" },
            childNodes: [],
          },
          makeButton(4, "Save"),
        ]),
        // Click canvas grid -> id must stay -1
        {
          type: RRWEB_EVENT_INCREMENTAL,
          timestamp: 1400,
          data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2, x: 50, y: 50 },
        },
        // Type into hidden contenteditable -> text must be ""
        {
          type: RRWEB_EVENT_INCREMENTAL,
          timestamp: 1500,
          data: { source: RRWEB_INC_INPUT, id: 3, text: "SECRET_CELL_VALUE_123" },
        },
        // Click Save button
        {
          type: RRWEB_EVENT_INCREMENTAL,
          timestamp: 1600,
          data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 4, x: 20, y: 20 },
        },
      ],
    };

    const customEvents = [
      {
        type: RRWEB_EVENT_CUSTOM,
        timestamp: 1300,
        data: { tag: "teachonce-phase-cut", payload: { id: "p2", title: "Enter in sheet", extra: "DROP" } },
      },
    ];

    const result = extractCleanedMultiStreamRecording([gmailStream, excelFrameStream], {
      customEvents,
    });
    const json = JSON.stringify(result.events);

    expect(json).not.toContain("iframe-cdn.other.test");
    expect(json).not.toContain("SECRET_CELL_VALUE_123");
    expect(json).not.toContain("Invoice #999");
    expect(json).not.toContain("secret=1");
    expect(json).not.toContain("DROP");
    expect(json).toContain("Archive");
    expect(json).toContain("Save");

    // Verify Meta hrefs: Gmail -> Excel topOrigin -> Gmail (returned!)
    const metas = result.events.filter(
      (ev) => (ev as { type?: number }).type === RRWEB_EVENT_META,
    ) as Array<{ data: { href: string } }>;
    expect(metas.map((m) => m.data.href)).toEqual([
      "https://mail.example.test",
      "https://excel-host.example.test",
      "https://mail.example.test",
    ]);

    // Verify ALL node IDs across all emitted FullSnapshots are globally unique
    const snapshots = result.events.filter(
      (ev) => (ev as { type?: number }).type === RRWEB_EVENT_FULL_SNAPSHOT,
    ) as Array<{ data: { node: { id: number; childNodes: Array<{ id: number }> } } }>;
    expect(snapshots).toHaveLength(3);
    const seenIds = new Set<number>();
    for (const snap of snapshots) {
      expect(seenIds.has(snap.data.node.id)).toBe(false);
      seenIds.add(snap.data.node.id);
      for (const child of snap.data.node.childNodes) {
        expect(seenIds.has(child.id)).toBe(false);
        seenIds.add(child.id);
      }
    }

    // Verify canvas click stayed -1 and hidden editor input stayed text: ""
    const clicks = result.events.filter((ev) => {
      const e = ev as { type?: number; data?: { source?: number; type?: number } };
      return e.type === RRWEB_EVENT_INCREMENTAL && e.data?.source === RRWEB_INC_MOUSE_INTERACTION && e.data?.type === RRWEB_MOUSE_CLICK;
    }) as Array<{ data: { id: number } }>;
    expect(clicks.some((c) => c.data.id === OUTSIDE_CONTROL_ID)).toBe(true);

    const inputs = result.events.filter((ev) => {
      const e = ev as { type?: number; data?: { source?: number } };
      return e.type === RRWEB_EVENT_INCREMENTAL && e.data?.source === RRWEB_INC_INPUT;
    }) as Array<{ data: { id: number; text: string } }>;
    expect(inputs).toHaveLength(1);
    expect(inputs[0].data.text).toBe("");
  });

  it("drops ALL labels in embedded frames of a tab when a screenshot of that tab has a mask, and isolates masks per tab", async () => {
    const tab1Top: RecordingStream = {
      meta: {
        streamId: "t1-top",
        tabId: 1,
        frameId: 0,
        topOrigin: "https://tab1.test",
        host: "tab1.test",
        interacted: true,
        startedAt: 1000,
      },
      events: [
        { type: RRWEB_EVENT_META, timestamp: 1000, data: { href: "https://tab1.test", width: 1000, height: 600 } },
        makeDocSnapshot(1000, [makeButton(2, "Tab1Btn")]),
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      ],
    };

    const tab1Frame: RecordingStream = {
      meta: {
        streamId: "t1-frame",
        tabId: 1,
        frameId: 5,
        topOrigin: "https://tab1.test",
        host: "tab1.test",
        interacted: true,
        startedAt: 1000,
      },
      events: [
        { type: RRWEB_EVENT_META, timestamp: 1000, data: { href: "https://frame.test", width: 500, height: 300 } },
        makeDocSnapshot(1000, [makeButton(2, "FrameSecretBtn")]),
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1150, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
        // Second page in the same embedded frame later in the recording — must ALSO lose its label.
        { type: RRWEB_EVENT_META, timestamp: 1500, data: { href: "https://frame.test/page2", width: 500, height: 300 } },
        makeDocSnapshot(1500, [makeButton(2, "FrameLaterBtn")]),
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1600, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      ],
    };

    const tab2Top: RecordingStream = {
      meta: {
        streamId: "t2-top",
        tabId: 2,
        frameId: 0,
        topOrigin: "https://tab2.test",
        host: "tab2.test",
        interacted: true,
        startedAt: 1000,
      },
      events: [
        { type: RRWEB_EVENT_META, timestamp: 1000, data: { href: "https://tab2.test", width: 1000, height: 600 } },
        makeDocSnapshot(1000, [makeButton(2, "Tab2SafeBtn")]),
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1200, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      ],
    };

    const streams = [tab1Top, tab1Frame, tab2Top];
    const initial = extractCleanedMultiStreamRecording(streams);
    const captureMetaById: Record<string, CaptureFrameMetadata> = {
      c1: { tabId: 1, viewport: { width: 1000, height: 600 } },
    };
    const inspectMaskedControls = vi.fn().mockResolvedValue({
      droppedOriginalIds: new Set<number>(),
      dropAll: false,
    });

    const drops = await computeMultiStreamMaskDrops(
      { captures: [{ id: "c1", at: 1300, phaseId: "p1", thumb: "data:image/jpeg;base64,AA" }] },
      streams,
      initial.streams,
      { c1: [{ id: "m1", x: 0.1, y: 0.1, w: 0.2, h: 0.2 }] },
      captureMetaById,
      {
        getImageSize: async () => ({ width: 1000, height: 600 }),
        inspectMaskedControls,
      },
    );

    // Every page of the embedded frame in tab 1 is dropped for the whole recording.
    expect(drops.droppedPagesByStream.get("t1-frame")?.has(0)).toBe(true);
    expect(drops.droppedPagesByStream.get("t1-frame")?.has(1)).toBe(true);
    // Tab 2 must NOT be inspected or dropped by Tab 1's screenshot.
    expect(drops.droppedPagesByStream.has("t2-top")).toBe(false);
    expect(drops.droppedControlsByStream.has("t2-top")).toBe(false);
    expect(inspectMaskedControls).toHaveBeenCalledTimes(1); // Only t1-top

    const cleaned = await cleanMultiStreamSession(
      {
        id: "sess-1",
        version: "1.0",
        workflowName: "Cross tab",
        href: "https://tab1.test/path",
        startedAt: 1000,
        endedAt: 2000,
        events: [],
        phases: [{ id: "p1", at: 1000, title: "Step 1" }],
        captures: [{ id: "c1", at: 1300, phaseId: "p1", thumb: "data:image/jpeg;base64,AA" }],
        privacy: {
          maskAllInputs: true,
          maskTextClass: "rr-mask",
          blockClass: "rr-block",
          ignoreClass: "rr-ignore",
          collectFonts: false,
        },
      },
      streams,
      captureMetaById,
      { c1: [{ id: "m1", x: 0.1, y: 0.1, w: 0.2, h: 0.2 }] },
      { reviewedAt: 2000 },
      {
        processImage: async (d) => d,
        getImageSize: async () => ({ width: 1000, height: 600 }),
        inspectMaskedControls,
      },
    );

    const outJson = JSON.stringify(cleaned);
    expect(outJson).not.toContain("FrameSecretBtn");
    expect(outJson).not.toContain("FrameLaterBtn");
    expect(outJson).toContain("Tab1Btn");
    expect(outJson).toContain("Tab2SafeBtn");
  });

  it("keeps embedded frame labels when the tab screenshot has no mask", async () => {
    const tab1Frame: RecordingStream = {
      meta: {
        streamId: "t1-frame",
        tabId: 1,
        frameId: 5,
        topOrigin: "https://tab1.test",
        host: "tab1.test",
        interacted: true,
        startedAt: 1000,
      },
      events: [
        { type: RRWEB_EVENT_META, timestamp: 1000, data: { href: "https://frame.test", width: 400, height: 200 } },
        makeDocSnapshot(1000, [makeButton(2, "Save")]),
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      ],
    };

    const initial = extractCleanedMultiStreamRecording([tab1Frame]);
    const inspectMaskedControls = vi.fn().mockResolvedValue({
      droppedOriginalIds: new Set<number>(),
      dropAll: false,
    });

    const drops = await computeMultiStreamMaskDrops(
      { captures: [{ id: "c1", at: 1200, phaseId: "p1", thumb: "data:image/jpeg;base64,AA" }] },
      [tab1Frame],
      initial.streams,
      { c1: [] },
      { c1: { tabId: 1, viewport: { width: 1000, height: 600 } } },
      {
        getImageSize: async () => ({ width: 1000, height: 600 }),
        inspectMaskedControls,
      },
    );

    expect(inspectMaskedControls).not.toHaveBeenCalled();
    expect(drops.droppedPagesByStream.size).toBe(0);
    expect(drops.droppedControlsByStream.size).toBe(0);
  });

  it("merges correctly when a Meta event has no FullSnapshot after it", () => {
    const stream: RecordingStream = {
      meta: {
        streamId: "s-no-snap",
        tabId: 1,
        frameId: 0,
        topOrigin: "https://app.example.test",
        host: "app.example.test",
        interacted: true,
        startedAt: 1000,
      },
      events: [
        { type: RRWEB_EVENT_META, timestamp: 1000, data: { href: "https://app.example.test/p1", width: 1000, height: 600 } },
        makeDocSnapshot(1000, [makeButton(2, "FirstPageBtn")]),
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
        // Meta with NO FullSnapshot after it, followed by an interaction.
        { type: RRWEB_EVENT_META, timestamp: 1200, data: { href: "https://app.example.test/p2", width: 800, height: 500 } },
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1300, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      ],
    };

    const result = extractCleanedMultiStreamRecording([stream]);
    const metas = result.events.filter((e) => (e as { type?: number }).type === RRWEB_EVENT_META) as Array<{
      timestamp: number;
      data: { href: string; width?: number };
    }>;
    expect(metas).toHaveLength(2);
    expect(metas[0].data.width).toBe(1000);
    expect(metas[1].data.width).toBe(800);
    // The second page had no snapshot/controls, so FirstPageBtn MUST NOT leak onto page 2.
    const snapshots = result.events.filter(
      (e) => (e as { type?: number }).type === RRWEB_EVENT_FULL_SNAPSHOT,
    ) as Array<{ data: { node: { childNodes: Array<{ attributes?: Record<string, string> }> } } }>;
    expect(snapshots).toHaveLength(2);
    expect(snapshots[0].data.node.childNodes[0]?.attributes?.["aria-label"]).toBe("FirstPageBtn");
    expect(snapshots[1].data.node.childNodes).toHaveLength(0);
  });

  it("finding 5: with A -> B -> A in one tab, attributes capture of second A to the second A stream", async () => {
    const streamA1: RecordingStream = {
      meta: {
        streamId: "s-a1",
        tabId: 1,
        frameId: 0,
        topOrigin: "https://a.example.test",
        host: "a.example.test",
        interacted: true,
        startedAt: 1000,
      },
      events: [
        { type: RRWEB_EVENT_META, timestamp: 1000, data: { href: "https://a.example.test", width: 1000, height: 600 } },
        makeDocSnapshot(1000, [makeButton(2, "BtnA1")]),
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 1100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 2 } },
      ],
    };
    const streamB: RecordingStream = {
      meta: {
        streamId: "s-b",
        tabId: 1,
        frameId: 0,
        topOrigin: "https://b.example.test",
        host: "b.example.test",
        interacted: true,
        startedAt: 2000,
      },
      events: [
        { type: RRWEB_EVENT_META, timestamp: 2000, data: { href: "https://b.example.test", width: 1000, height: 600 } },
        makeDocSnapshot(2000, [makeButton(3, "BtnB")]),
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 2100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 3 } },
      ],
    };
    const streamA2: RecordingStream = {
      meta: {
        streamId: "s-a2",
        tabId: 1,
        frameId: 0,
        topOrigin: "https://a.example.test",
        host: "a.example.test",
        interacted: true,
        startedAt: 3000,
      },
      events: [
        { type: RRWEB_EVENT_META, timestamp: 3000, data: { href: "https://a.example.test", width: 1000, height: 600 } },
        makeDocSnapshot(3000, [makeButton(4, "BtnA2")]),
        { type: RRWEB_EVENT_INCREMENTAL, timestamp: 3100, data: { source: RRWEB_INC_MOUSE_INTERACTION, type: RRWEB_MOUSE_CLICK, id: 4 } },
      ],
    };

    const streams = [streamA1, streamB, streamA2];
    const initial = extractCleanedMultiStreamRecording(streams);
    const inspectedStreams: unknown[] = [];
    const inspectMaskedControls = vi.fn().mockImplementation(async (events: unknown[]) => {
      inspectedStreams.push(events);
      return { droppedOriginalIds: new Set([4]), dropAll: false };
    });

    const drops = await computeMultiStreamMaskDrops(
      { captures: [{ id: "c-a2", at: 3500, phaseId: "p1", thumb: "data:image/jpeg;base64,AA" }] },
      streams,
      initial.streams,
      { "c-a2": [{ id: "m1", x: 0.1, y: 0.1, w: 0.2, h: 0.2 }] },
      { "c-a2": { tabId: 1, viewport: { width: 1000, height: 600 } } },
      {
        getImageSize: async () => ({ width: 1000, height: 600 }),
        inspectMaskedControls,
      },
    );

    expect(inspectMaskedControls).toHaveBeenCalledTimes(1);
    expect(inspectedStreams[0]).toBe(streamA2.events);
    expect([...(drops.droppedControlsByStream.get("s-a2") ?? [])]).toEqual(["0:4"]);
    expect(drops.droppedControlsByStream.has("s-b")).toBe(false);
    expect(drops.droppedControlsByStream.has("s-a1")).toBe(false);
  });
});
