export const RRWEB_NODE_DOCUMENT = 0;
export const RRWEB_NODE_ELEMENT = 2;
export const RRWEB_NODE_TEXT = 3;

export interface PrivateNode {
  id: number;
  type: number;
  tagName?: string;
  attributes: Record<string, string>;
  textContent: string;
  parentId: number | null;
  children: number[];
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function applyAttributes(
  target: Record<string, string>,
  raw: Record<string, unknown>,
): void {
  for (const [k, v] of Object.entries(raw)) {
    const key = k.toLowerCase();
    if (v === null) {
      delete target[key];
    } else if (typeof v === "string") {
      target[key] = v;
    } else if (v === true) {
      target[key] = "true";
    }
  }
}

interface PendingLink {
  parentId: number;
  childId: number;
  nextId: number | null;
}

export class PageTree {
  readonly nodes = new Map<number, PrivateNode>();
  private readonly pendingByParent = new Map<number, Array<{ childId: number; nextId: number | null }>>();
  private readonly usedIds = new Set<number>();
  private nextSynthId = 1_000_000;

  reset(): void {
    this.nodes.clear();
    this.pendingByParent.clear();
    this.usedIds.clear();
  }

  allocSynthId(): number {
    while (this.usedIds.has(this.nextSynthId)) this.nextSynthId += 1;
    const id = this.nextSynthId++;
    this.usedIds.add(id);
    return id;
  }

  private detachFromParent(childId: number, parentId: number | null): void {
    if (parentId === null) return;
    const parent = this.nodes.get(parentId);
    if (parent) {
      parent.children = parent.children.filter((c) => c !== childId);
    }
  }

  attachChild(parentId: number, childId: number, nextId: number | null = null): void {
    const child = this.nodes.get(childId);
    if (!child) return;

    if (child.parentId !== null && child.parentId !== parentId) {
      this.detachFromParent(childId, child.parentId);
    }

    const parent = this.nodes.get(parentId);
    if (!parent) {
      child.parentId = parentId;
      const waiting = this.pendingByParent.get(parentId) ?? [];
      if (!waiting.some((w) => w.childId === childId)) {
        waiting.push({ childId, nextId });
        this.pendingByParent.set(parentId, waiting);
      }
      return;
    }

    child.parentId = parentId;
    const existingIdx = parent.children.indexOf(childId);
    if (existingIdx !== -1) parent.children.splice(existingIdx, 1);

    if (nextId !== null) {
      const insertIdx = parent.children.indexOf(nextId);
      if (insertIdx !== -1) {
        parent.children.splice(insertIdx, 0, childId);
        return;
      }
    }
    parent.children.push(childId);
  }

  registerNode(raw: unknown, parentId: number | null): PrivateNode | null {
    if (!isRecord(raw) || typeof raw.id !== "number") return null;
    const id = raw.id;
    this.usedIds.add(id);

    const attributes: Record<string, string> = {};
    if (isRecord(raw.attributes)) applyAttributes(attributes, raw.attributes);

    const node: PrivateNode = {
      id,
      type: typeof raw.type === "number" ? raw.type : -1,
      tagName: typeof raw.tagName === "string" ? raw.tagName.toLowerCase() : undefined,
      attributes,
      textContent: typeof raw.textContent === "string" ? raw.textContent : "",
      parentId: null,
      children: [],
    };
    this.nodes.set(id, node);

    if (parentId !== null) this.attachChild(parentId, id);

    const waiting = this.pendingByParent.get(id);
    if (waiting) {
      this.pendingByParent.delete(id);
      this.attachBatch(waiting.map((w) => ({ parentId: id, ...w })));
    }

    if (Array.isArray(raw.childNodes)) {
      for (const rawChild of raw.childNodes) {
        this.registerNode(rawChild, id);
      }
    }
    return node;
  }

  private attachBatch(links: PendingLink[]): void {
    const remaining = [...links];
    const pendingIds = new Set(remaining.map((l) => l.childId));

    // Attach links whose nextId is already in the DOM (or null) first so sibling
    // order is preserved regardless of the order mutations arrive in a batch.
    while (remaining.length > 0) {
      let progressed = false;
      for (let i = 0; i < remaining.length; ) {
        const link = remaining[i];
        const parent = this.nodes.get(link.parentId);
        const waitingForSibling =
          link.nextId !== null &&
          pendingIds.has(link.nextId) &&
          (!parent || !parent.children.includes(link.nextId));
        if (!waitingForSibling) {
          this.attachChild(link.parentId, link.childId, link.nextId);
          pendingIds.delete(link.childId);
          remaining.splice(i, 1);
          progressed = true;
        } else {
          i += 1;
        }
      }
      if (!progressed) {
        for (const link of remaining) {
          this.attachChild(link.parentId, link.childId, link.nextId);
        }
        break;
      }
    }
  }

  applyMutation(data: Record<string, unknown>): void {
    if (Array.isArray(data.removes)) {
      for (const r of data.removes) {
        if (!isRecord(r) || typeof r.id !== "number") continue;
        if (typeof r.parentId === "number") {
          this.detachFromParent(r.id, r.parentId);
          const waiting = this.pendingByParent.get(r.parentId);
          if (waiting) {
            this.pendingByParent.set(
              r.parentId,
              waiting.filter((w) => w.childId !== r.id),
            );
          }
        }
        const node = this.nodes.get(r.id);
        if (node && node.parentId !== null) {
          this.detachFromParent(r.id, node.parentId);
          node.parentId = null;
        }
      }
    }

    if (Array.isArray(data.adds)) {
      const links: PendingLink[] = [];
      for (const add of data.adds) {
        if (!isRecord(add) || !isRecord(add.node)) continue;
        const registered = this.registerNode(add.node, null);
        if (registered && typeof add.parentId === "number") {
          links.push({
            parentId: add.parentId,
            childId: registered.id,
            nextId: typeof add.nextId === "number" ? add.nextId : null,
          });
        }
      }
      this.attachBatch(links);
    }

    if (Array.isArray(data.attributes)) {
      for (const entry of data.attributes) {
        if (!isRecord(entry) || typeof entry.id !== "number" || !isRecord(entry.attributes)) {
          continue;
        }
        const node = this.nodes.get(entry.id);
        if (node) applyAttributes(node.attributes, entry.attributes);
      }
    }

    if (Array.isArray(data.texts)) {
      for (const t of data.texts) {
        if (!isRecord(t) || typeof t.id !== "number") continue;
        const node = this.nodes.get(t.id);
        if (node && typeof t.value === "string") node.textContent = t.value;
      }
    }
  }

  findAncestor(id: number, match: (node: PrivateNode) => boolean): PrivateNode | null {
    let cur = this.nodes.get(id);
    const seen = new Set<number>();
    while (cur && !seen.has(cur.id)) {
      seen.add(cur.id);
      if (match(cur)) return cur;
      cur = cur.parentId === null ? undefined : this.nodes.get(cur.parentId);
    }
    return null;
  }
}
