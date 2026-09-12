import { Popover } from "./Popover";
import styles from "./WorkflowActionsMenu.module.css";

/*
 * Figma page 05 — Workflow Actions Menu 160:1555, 250 wide.
 *
 * Four items, each a label over a supporting line. Delete is the only one that
 * changes colour, and it also names its consequence — "Move to archive" — so
 * the destructive item is not marked by red alone (195:5).
 */

export interface WorkflowActionsMenuProps {
  onClose: () => void;
  onEdit: () => void;
  onDuplicate: () => void;
  onShare: () => void;
  onDelete: () => void;
}

export function WorkflowActionsMenu({
  onClose,
  onEdit,
  onDuplicate,
  onShare,
  onDelete,
}: WorkflowActionsMenuProps) {
  const items = [
    { label: "Edit workflow", supporting: "Update name and phases", run: onEdit },
    { label: "Duplicate", supporting: "Create a reusable copy", run: onDuplicate },
    { label: "Share", supporting: "Copy a review link", run: onShare },
    { label: "Delete workflow", supporting: "Move to archive", run: onDelete, danger: true },
  ];

  return (
    <Popover label="Workflow actions" onClose={onClose} align="end" dense>
      <ul className={styles.list}>
        {items.map((item) => (
          <li key={item.label}>
            <button
              type="button"
              className={styles.item}
              data-danger={item.danger || undefined}
              onClick={() => {
                item.run();
                onClose();
              }}
            >
              <span className={styles.label}>{item.label}</span>
              <span className={styles.supporting}>{item.supporting}</span>
            </button>
          </li>
        ))}
      </ul>
    </Popover>
  );
}
