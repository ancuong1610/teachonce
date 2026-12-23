import {
  PRIVACY_DEFAULTS,
  RRWEB_EVENT_FULL_SNAPSHOT,
  RRWEB_EVENT_INCREMENTAL,
  RRWEB_INC_MUTATION,
  RRWEB_NODE_DOCUMENT,
  RRWEB_NODE_ELEMENT,
  maskInputFn,
  type ExtensionMessage,
} from "@teachonce/shared";
import { record } from "rrweb";

const BATCH_INTERVAL_MS = 500;
const RETRY_BASE_MS = 250;
const RETRY_MAX_MS = 1500;
const STOP_FLUSH_DEADLINE_MS = 2500;
export const MAX_UNINTERACTED_EVENTS = 5000;
export const MAX_UNINTERACTED_BYTES = 5 * 1024 * 1024;
const OVERLAY_HOST_ID = "teachonce-overlay-host";

function estimateEventBytes(event: unknown): number {
  try {
    return JSON.stringify(event)?.length ?? 0;
  } catch {
    return 0;
  }
}

const uid = () =>
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;

function isFromOverlay(target: EventTarget | null): boolean {
  if (!(target instanceof Node)) return false;
  const host = document.getElementById(OVERLAY_HOST_ID);
  if (!host) return false;
  if (host === target || host.contains(target)) return true;
  const root = target.getRootNode?.();
  return Boolean(root instanceof ShadowRoot && root.host === host);
}

interface PendingBatch {
  seq: number;
  events: unknown[];
  interacted: boolean;
  startedAt: number;
}

interface BatchAck {
  accepted?: boolean;
  status?: "ok" | "duplicate" | "gap" | "out_of_order" | "ignored";
}

export class FrameRecorder {
  private recordingId: string | null = null;
  private streamId = uid();
  private startedAt = 0;
  /** Next sequence number to hand out to a new batch. */
  private seq = 0;
  private interacted = false;
  private buffer: unknown[] = [];
  private bufferBytes = 0;
  private takingCheckout = false;
  /** Batches cut but not yet acknowledged, oldest first. Sent again until the background acks them. */
  private queue: PendingBatch[] = [];
  private flushInFlight: Promise<boolean> | null = null;
  private flushTimer: number | null = null;
  private retryTimer: number | null = null;
  private retryDelayMs = RETRY_BASE_MS;
  private stopRrweb: (() => void) | null = null;
  private disposed = false;
  /** Node IDs of iframe elements and any child-document subtrees rrweb 2.x still attaches to. */
  private iframeElementIds = new Set<number>();
  private iframeSubtreeIds = new Set<number>();

  start(): void {
    window.addEventListener("click", this.onTrustedInteraction, true);
    window.addEventListener("input", this.onTrustedInteraction, true);
    window.addEventListener("keydown", this.onKeyDown, true);
    window.addEventListener("pagehide", this.onPageHide, true);
    window.addEventListener("pageshow", this.onPageShow, true);
    chrome.runtime?.onMessage?.addListener(this.onRuntimeMessage);

    // Ask the background whether a recording is already running (handles reloads,
    // new tabs, and newly created iframes).
    void chrome.runtime
      ?.sendMessage({ type: "TEACHONCE_QUERY_RECORDING" } satisfies ExtensionMessage)
      .then((res: unknown) => {
        if (this.disposed) return;
        const r = res as
          | { active?: boolean; recordingId?: string; startedAt?: number }
          | undefined;
        if (r?.active && typeof r.recordingId === "string") {
          this.beginRecording(r.recordingId, r.startedAt ?? Date.now());
        }
      })
      .catch(() => undefined);
  }

  dispose(): void {
    this.disposed = true;
    this.sendFireAndForget();
    this.teardownRecording();
    window.removeEventListener("click", this.onTrustedInteraction, true);
    window.removeEventListener("input", this.onTrustedInteraction, true);
    window.removeEventListener("keydown", this.onKeyDown, true);
    window.removeEventListener("pagehide", this.onPageHide, true);
    window.removeEventListener("pageshow", this.onPageShow, true);
    chrome.runtime?.onMessage?.removeListener(this.onRuntimeMessage);
  }

  private teardownRecording(): void {
    this.clearTimers();
    if (this.stopRrweb) {
      try {
        this.stopRrweb();
      } catch {
        /* ignore teardown errors */
      }
      this.stopRrweb = null;
    }
    this.recordingId = null;
    this.interacted = false;
    this.queue = [];
    this.buffer = [];
    this.bufferBytes = 0;
    this.iframeElementIds.clear();
    this.iframeSubtreeIds.clear();
  }

  private clearTimers(): void {
    if (this.flushTimer !== null) {
      window.clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }
    if (this.retryTimer !== null) {
      window.clearTimeout(this.retryTimer);
      this.retryTimer = null;
    }
  }

  private beginRecording(recordingId: string, _startedAt: number, forceNewStream = false): void {
    if (!forceNewStream && this.recordingId === recordingId && this.stopRrweb) return;
    if (this.stopRrweb) {
      this.clearTimers();
      try {
        this.stopRrweb();
      } catch {
        /* ignore teardown errors */
      }
      this.stopRrweb = null;
    }
    this.recordingId = recordingId;
    this.streamId = uid();
    this.startedAt = Date.now();
    this.seq = 0;
    this.interacted = false;
    this.buffer = [];
    this.bufferBytes = 0;
    this.takingCheckout = false;
    this.queue = [];
    this.retryDelayMs = RETRY_BASE_MS;
    this.iframeElementIds.clear();
    this.iframeSubtreeIds.clear();

    this.stopRrweb =
      record({
        emit: (event) => {
          if (this.shouldDropIframeEvent(event)) return;
          this.buffer.push(event);
          this.bufferBytes += estimateEventBytes(event);
          if (!this.interacted) {
            if (
              !this.takingCheckout &&
              (this.buffer.length > MAX_UNINTERACTED_EVENTS ||
                this.bufferBytes > MAX_UNINTERACTED_BYTES)
            ) {
              this.buffer = [];
              this.bufferBytes = 0;
              this.takingCheckout = true;
              try {
                (record as { takeFullSnapshot?: (isCheckout?: boolean) => void }).takeFullSnapshot?.(
                  true,
                );
              } catch {
                /* ignore checkout errors */
              } finally {
                this.takingCheckout = false;
              }
            }
            return;
          }
          this.scheduleFlush();
        },
        maskAllInputs: PRIVACY_DEFAULTS.maskAllInputs,
        maskInputFn,
        maskTextClass: PRIVACY_DEFAULTS.maskTextClass,
        blockClass: PRIVACY_DEFAULTS.blockClass,
        blockSelector: "iframe",
        ignoreClass: PRIVACY_DEFAULTS.ignoreClass,
        collectFonts: PRIVACY_DEFAULTS.collectFonts,
        recordCanvas: false,
      }) ?? null;
  }

  /**
   * rrweb 2.1.x still calls onceIframeLoaded/onIframeLoad on <iframe> elements
   * even when blockSelector: "iframe" is set, which makes the parent recorder
   * emit events for same-origin iframes (duplicating the iframe's own stream).
   * Track iframe elements and any Document subtrees attached under them so
   * this recorder emits only its own document's events.
   */
  private shouldDropIframeEvent(event: unknown): boolean {
    if (!event || typeof event !== "object") return false;
    const ev = event as { type?: number; data?: Record<string, unknown> };
    const data = ev.data;
    if (!data || typeof data !== "object") return false;

    const collectSubtreeIds = (node: unknown, target: Set<number>): void => {
      if (!node || typeof node !== "object") return;
      const n = node as { id?: number; type?: number; tagName?: string; childNodes?: unknown[] };
      if (typeof n.id === "number") {
        target.add(n.id);
        if (n.type === RRWEB_NODE_ELEMENT && typeof n.tagName === "string" && n.tagName.toLowerCase() === "iframe") {
          this.iframeElementIds.add(n.id);
        }
      }
      if (Array.isArray(n.childNodes)) {
        for (const child of n.childNodes) collectSubtreeIds(child, target);
      }
    };

    if (ev.type === RRWEB_EVENT_FULL_SNAPSHOT && data.node) {
      this.iframeElementIds.clear();
      this.iframeSubtreeIds.clear();
      const indexSnapshot = (node: unknown, insideIframe: boolean): void => {
        if (!node || typeof node !== "object") return;
        const n = node as { id?: number; type?: number; tagName?: string; childNodes?: unknown[] };
        const isIframeEl =
          n.type === RRWEB_NODE_ELEMENT &&
          typeof n.tagName === "string" &&
          n.tagName.toLowerCase() === "iframe";
        if (typeof n.id === "number") {
          if (isIframeEl) this.iframeElementIds.add(n.id);
          if (insideIframe) this.iframeSubtreeIds.add(n.id);
        }
        if (Array.isArray(n.childNodes)) {
          for (const child of n.childNodes) indexSnapshot(child, insideIframe || isIframeEl);
        }
      };
      indexSnapshot(data.node, false);
      return false;
    }

    if (ev.type !== RRWEB_EVENT_INCREMENTAL) return false;

    if (data.source === RRWEB_INC_MUTATION) {
      const adds = Array.isArray(data.adds) ? data.adds : [];
      if (adds.length > 0) {
        const keptAdds: unknown[] = [];
        for (const rawAdd of adds) {
          const add = rawAdd as { parentId?: number; node?: { id?: number; type?: number; tagName?: string; childNodes?: unknown[] } };
          const parentId = typeof add.parentId === "number" ? add.parentId : -1;
          const isChildDocAttach =
            this.iframeElementIds.has(parentId) ||
            this.iframeSubtreeIds.has(parentId) ||
            add.node?.type === RRWEB_NODE_DOCUMENT;
          if (isChildDocAttach) {
            collectSubtreeIds(add.node, this.iframeSubtreeIds);
            continue;
          }
          // Index newly added <iframe> elements in our own document.
          if (add.node) {
            const indexAdded = (n: unknown): void => {
              if (!n || typeof n !== "object") return;
              const el = n as { id?: number; type?: number; tagName?: string; childNodes?: unknown[] };
              if (
                typeof el.id === "number" &&
                el.type === RRWEB_NODE_ELEMENT &&
                typeof el.tagName === "string" &&
                el.tagName.toLowerCase() === "iframe"
              ) {
                this.iframeElementIds.add(el.id);
              }
              if (Array.isArray(el.childNodes)) {
                for (const c of el.childNodes) indexAdded(c);
              }
            };
            indexAdded(add.node);
          }
          keptAdds.push(rawAdd);
        }
        if (keptAdds.length === 0) {
          const removes = Array.isArray(data.removes) ? data.removes : [];
          const texts = Array.isArray(data.texts) ? data.texts : [];
          const attrs = Array.isArray(data.attributes) ? data.attributes : [];
          if (removes.length === 0 && texts.length === 0 && attrs.length === 0) {
            return true;
          }
        }
        data.adds = keptAdds;
      }
      return false;
    }

    const targetId = typeof data.id === "number" ? data.id : -1;
    if (this.iframeSubtreeIds.has(targetId)) {
      return true;
    }

    return false;
  }

  private async stopAndFlush(): Promise<void> {
    this.clearTimers();
    if (this.stopRrweb) {
      try {
        this.stopRrweb();
      } catch {
        /* ignore teardown errors */
      }
      this.stopRrweb = null;
    }

    if (!this.interacted) {
      this.teardownRecording();
      return;
    }

    const deadline = Date.now() + STOP_FLUSH_DEADLINE_MS;
    while (this.recordingId && Date.now() < deadline) {
      if (this.flushInFlight) {
        const done = await this.flushInFlight;
        if (!done) {
          await new Promise((r) => setTimeout(r, 100));
        }
        continue;
      }
      if (this.queue.length === 0 && this.buffer.length === 0 && (this.seq > 0 || !this.interacted)) {
        break;
      }
      const ok = await this.flushOnce(true);
      if (ok && this.queue.length === 0 && this.buffer.length === 0) break;
      if (!ok) {
        await new Promise((r) => setTimeout(r, 150));
      }
    }

    this.teardownRecording();
  }

  private scheduleFlush(): void {
    if (this.flushTimer !== null || this.retryTimer !== null) return;
    this.flushTimer = window.setTimeout(() => {
      this.flushTimer = null;
      void this.flushOnce(false);
    }, BATCH_INTERVAL_MS);
  }

  private scheduleRetry(): void {
    if (this.retryTimer !== null || !this.recordingId || this.disposed) return;
    const delay = this.retryDelayMs;
    this.retryDelayMs = Math.min(RETRY_MAX_MS, this.retryDelayMs * 2);
    this.retryTimer = window.setTimeout(() => {
      this.retryTimer = null;
      void this.flushOnce(true);
    }, delay);
  }

  /** Cut the buffer into a new batch with the next sequence number and queue it. */
  private cutBatch(force: boolean): PendingBatch | null {
    if (!this.interacted) return null;
    if (this.buffer.length === 0 && !force) return null;
    if (this.buffer.length === 0 && this.seq === 0 && !this.interacted) return null;
    const batch: PendingBatch = {
      seq: this.seq++,
      events: this.buffer,
      interacted: this.interacted,
      startedAt: this.startedAt,
    };
    this.buffer = [];
    this.bufferBytes = 0;
    this.queue.push(batch);
    return batch;
  }

  private buildMessage(batch: PendingBatch): ExtensionMessage {
    return {
      type: "TEACHONCE_STREAM_BATCH",
      recordingId: this.recordingId!,
      streamId: this.streamId,
      seq: batch.seq,
      events: batch.events,
      interacted: batch.interacted,
      topOrigin: window === window.top ? window.location.origin : "",
      startedAt: batch.startedAt,
    };
  }

  private flushOnce(force: boolean): Promise<boolean> {
    if (this.flushInFlight) return this.flushInFlight;
    if (!this.recordingId || !this.interacted) return Promise.resolve(true);

    const batch = this.queue[0] ?? this.cutBatch(force);
    if (!batch) return Promise.resolve(true);

    const msg = this.buildMessage(batch);
    const p = (async () => {
      try {
        const ack = (await chrome.runtime?.sendMessage(msg)) as BatchAck | undefined;
        if (ack?.accepted || ack?.status === "duplicate") {
          if (this.queue[0] === batch) this.queue.shift();
          this.retryDelayMs = RETRY_BASE_MS;
          if ((this.queue.length > 0 || this.buffer.length > 0) && this.stopRrweb) {
            this.scheduleFlush();
          }
          return true;
        }
        if (ack?.status === "ignored") {
          // Recording is no longer active on the background worker.
          this.teardownRecording();
          return true;
        }
        this.scheduleRetry();
        return false;
      } catch {
        this.scheduleRetry();
        return false;
      }
    })().finally(() => {
      this.flushInFlight = null;
    });

    this.flushInFlight = p;
    return p;
  }

  /**
   * Send every unacknowledged batch again and the buffer as the next batch, without waiting.
   * Untouched frames send nothing so no page content ever leaves memory.
   */
  private sendFireAndForget(): void {
    if (!this.recordingId || !this.interacted) return;
    this.cutBatch(true);
    for (const batch of this.queue) {
      try {
        void chrome.runtime?.sendMessage(this.buildMessage(batch))?.catch(() => undefined);
      } catch {
        /* extension context invalidated */
        return;
      }
    }
  }

  private onTrustedInteraction = (e: Event): void => {
    if (!e.isTrusted) return;
    if (!this.recordingId) return;
    if (isFromOverlay(e.target)) return;
    this.interacted = true;
    this.scheduleFlush();
    if (e.type === "click") {
      void chrome.runtime
        ?.sendMessage({
          type: "TEACHONCE_AUTO_CAPTURE_HINT",
          trigger: "click",
        } satisfies ExtensionMessage)
        ?.catch(() => undefined);
      // Send at once: a click may navigate away before the 500 ms timer fires. Wait one task so
      // rrweb's own listener has put the click into the buffer first.
      window.setTimeout(() => {
        if (!this.disposed) void this.flushOnce(false);
      }, 0);
    }
  };

  private onKeyDown = (e: KeyboardEvent): void => {
    if (!e.isTrusted || e.key !== "Enter") return;
    if (!this.recordingId) return;
    if (isFromOverlay(e.target)) return;
    void chrome.runtime
      ?.sendMessage({
        type: "TEACHONCE_AUTO_CAPTURE_HINT",
        trigger: "enter",
      } satisfies ExtensionMessage)
      ?.catch(() => undefined);
  };

  private onPageHide = (): void => {
    if (this.recordingId) {
      this.sendFireAndForget();
    }
  };

  private onPageShow = (e: PageTransitionEvent): void => {
    if (!e.persisted || this.disposed) return;
    // Back from the back/forward cache: ask the background whether a recording is active.
    // If active, start a fresh stream (new streamId & startedAt) so mask attribution matches
    // the second visit; otherwise tear rrweb down.
    void chrome.runtime
      ?.sendMessage({ type: "TEACHONCE_QUERY_RECORDING" } satisfies ExtensionMessage)
      .then((res: unknown) => {
        if (this.disposed) return;
        const r = res as
          | { active?: boolean; recordingId?: string; startedAt?: number }
          | undefined;
        if (r?.active && typeof r.recordingId === "string") {
          this.beginRecording(r.recordingId, r.startedAt ?? Date.now(), true);
        } else {
          this.teardownRecording();
        }
      })
      .catch(() => {
        if (!this.disposed) this.teardownRecording();
      });
  };

  private onRuntimeMessage = (
    raw: unknown,
    _sender: chrome.runtime.MessageSender,
    sendResponse: (response?: unknown) => void,
  ): boolean => {
    const msg = raw as ExtensionMessage;
    if (!msg || typeof msg.type !== "string") return false;

    if (msg.type === "TEACHONCE_RECORDING_STARTED") {
      this.beginRecording(msg.recordingId, msg.startedAt);
      return false;
    }

    if (msg.type === "TEACHONCE_RECORDING_STOPPED") {
      if (this.recordingId === msg.recordingId) {
        void this.stopAndFlush().then(() => sendResponse({ ok: true }));
        return true;
      }
      sendResponse({ ok: true });
      return false;
    }

    return false;
  };
}
