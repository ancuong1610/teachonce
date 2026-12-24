import type { Preview } from "./api";
import type { EmailField, RowCell } from "./PreviewBlocks";

const FIELD_NAMES: Record<string, string> = {
  From: "From",
  Subject: "Subject",
  internalDate: "Received",
  snippet: "In the text",
};

const pad = (n: number) => String(n).padStart(2, "0");

/** Gmail gives the time in milliseconds; show it the way the sheet writes it. */
function readable(value: string): string {
  if (!value || !Number.isFinite(Number(value))) return value;
  const d = new Date(Number(value));
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** Which text of the email goes into which cell, numbered in column order. */
export function toBlocks(preview: Preview): { fields: EmailField[]; cells: RowCell[] } {
  const email = preview.email ?? {};
  const columns = preview.columns ?? [];
  const cells = columns.map((c, i) => ({
    name: c.name,
    value: c.value,
    // An empty cell took no text, so it points at none.
    mark: c.value !== "" && c.source !== null && c.source in email ? i + 1 : null,
  }));
  const fields = Object.entries(email).map(([field, value]) => ({
    name: FIELD_NAMES[field] ?? field,
    // The time is shown as the cell has it, so the two can never disagree (time zones).
    value:
      field === "internalDate"
        ? (cells.find((_, i) => columns[i].source === field)?.value || readable(value))
        : value,
    marks: cells.flatMap((cell, i) => (cell.mark !== null && columns[i].source === field ? [cell.mark] : [])),
  }));
  return { fields, cells };
}
