import {
  RRWEB_NODE_ELEMENT,
  RRWEB_NODE_TEXT,
  type PrivateNode,
} from "./pageTree";

const MAX_LABEL_LENGTH = 80;

const NO_LABEL_TAGS = new Set(["a"]);
const NO_LABEL_ROLES = new Set(["link", "option", "gridcell"]);

const INPUT_LIKE_TAGS = new Set(["input", "textarea", "select"]);
const INPUT_LIKE_ROLES = new Set(["textbox", "combobox"]);

const BUTTON_LIKE_TAGS = new Set(["button"]);
const BUTTON_LIKE_ROLES = new Set([
  "button",
  "menuitem",
  "tab",
  "columnheader",
  "checkbox",
  "radio",
]);

const CONTROL_TAGS = new Set([...BUTTON_LIKE_TAGS, ...INPUT_LIKE_TAGS, ...NO_LABEL_TAGS]);
const CONTROL_ROLES = new Set([...BUTTON_LIKE_ROLES, ...INPUT_LIKE_ROLES, ...NO_LABEL_ROLES]);
const EDITABLE_TAGS = new Set(["input", "textarea"]);
const EDITABLE_ROLES = new Set(["textbox", "combobox"]);

function collapseWhitespace(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

function normalizeLabel(value: string | undefined): string | null {
  if (!value) return null;
  const collapsed = collapseWhitespace(value);
  return collapsed && collapsed.length <= MAX_LABEL_LENGTH ? collapsed : null;
}

export function getRole(node: PrivateNode): string | undefined {
  return node.attributes.role?.trim().toLowerCase() || undefined;
}

function matchesTagOrRole(
  node: PrivateNode,
  tags: Set<string>,
  roles: Set<string>,
): boolean {
  if (node.type !== RRWEB_NODE_ELEMENT) return false;
  if (node.tagName && tags.has(node.tagName)) return true;
  const role = getRole(node);
  return Boolean(role && roles.has(role));
}

export function isControlNode(node: PrivateNode): boolean {
  return matchesTagOrRole(node, CONTROL_TAGS, CONTROL_ROLES);
}

function isEditableNode(node: PrivateNode): boolean {
  if (matchesTagOrRole(node, EDITABLE_TAGS, EDITABLE_ROLES)) return true;
  if (node.type !== RRWEB_NODE_ELEMENT || !("contenteditable" in node.attributes)) {
    return false;
  }
  const val = node.attributes.contenteditable.trim().toLowerCase();
  return val === "" || val === "true" || val === "plaintext-only";
}

export function isPasswordNode(node: PrivateNode): boolean {
  if (node.type !== RRWEB_NODE_ELEMENT || node.tagName !== "input") return false;
  if ("data-rr-is-password" in node.attributes) {
    const val = node.attributes["data-rr-is-password"];
    if (val !== "false" && val !== "") return true;
  }
  return node.attributes.type?.trim().toLowerCase() === "password";
}

function collectButtonText(rootId: number, nodes: Map<number, PrivateNode>): string | null {
  const parts: string[] = [];
  const visit = (id: number, isRoot: boolean) => {
    const node = nodes.get(id);
    if (!node) return;
    if (node.type === RRWEB_NODE_TEXT) {
      if (node.textContent) parts.push(node.textContent);
      return;
    }
    if (node.type !== RRWEB_NODE_ELEMENT) return;
    if (!isRoot && (isControlNode(node) || isEditableNode(node))) return;
    if (node.tagName === "script" || node.tagName === "style") return;
    for (const childId of node.children) visit(childId, false);
  };
  visit(rootId, true);
  return normalizeLabel(parts.join(" "));
}

export function computeControlLabel(
  node: PrivateNode,
  nodes: Map<number, PrivateNode>,
): string | null {
  let parentId = node.parentId;
  while (parentId !== null) {
    const anc = nodes.get(parentId);
    if (!anc) break;
    if (isEditableNode(anc)) return null;
    parentId = anc.parentId;
  }

  if (matchesTagOrRole(node, NO_LABEL_TAGS, NO_LABEL_ROLES)) return null;

  const rawAria = node.attributes["aria-label"];
  if (isEditableNode(node) || matchesTagOrRole(node, INPUT_LIKE_TAGS, INPUT_LIKE_ROLES)) {
    return normalizeLabel(rawAria);
  }

  if (matchesTagOrRole(node, BUTTON_LIKE_TAGS, BUTTON_LIKE_ROLES)) {
    const aria = normalizeLabel(rawAria);
    if (aria) return aria;
    if (rawAria && collapseWhitespace(rawAria).length > MAX_LABEL_LENGTH) return null;
    return collectButtonText(node.id, nodes);
  }

  return null;
}
