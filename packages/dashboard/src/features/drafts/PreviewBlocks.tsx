/*
 * Fixed building blocks for the preview: an email, and the row it becomes.
 * They only draw what they are given, so something else could put them together later.
 * A field and the cell that takes its text share a number and a colour.
 */
import styles from "./Preview.module.css";

export interface EmailField {
  name: string;
  value: string;
  /** Number of the cell that takes this text, if any. */
  marks: number[];
}

export interface RowCell {
  name: string;
  value: string;
  mark: number | null;
}

const tone = (mark: number) => String(((mark - 1) % 4) + 1);

function Mark({ n }: { n: number }) {
  return (
    <span className={styles.mark} data-tone={tone(n)}>
      {n}
    </span>
  );
}

export function EmailBlock({ fields }: { fields: EmailField[] }) {
  return (
    <dl className={styles.email}>
      {fields.map((f) => (
        <div key={f.name} className={styles.field}>
          <dt>{f.name}</dt>
          <dd data-tone={f.marks[0] ? tone(f.marks[0]) : undefined}>
            {f.marks.map((n) => (
              <Mark key={n} n={n} />
            ))}
            {f.value || <em>empty</em>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** With `onPick`, every cell is a button for pointing at the wrong one. */
export function RowBlock({ cells, onPick }: { cells: RowCell[]; onPick?: (name: string) => void }) {
  return (
    <div className={styles.scroll}>
      <table className={styles.row}>
        <thead>
          <tr>
            {cells.map((c) => (
              <th key={c.name} scope="col">
                {c.mark !== null && <Mark n={c.mark} />}
                {c.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            {cells.map((c) => {
              const text = c.value || <em>empty</em>;
              return (
                <td key={c.name} data-label={c.name} data-tone={c.mark !== null ? tone(c.mark) : undefined}>
                  {onPick ? (
                    <button type="button" aria-label={`${c.name} is wrong`} onClick={() => onPick(c.name)}>
                      {text}
                    </button>
                  ) : (
                    text
                  )}
                </td>
              );
            })}
          </tr>
        </tbody>
      </table>
    </div>
  );
}
