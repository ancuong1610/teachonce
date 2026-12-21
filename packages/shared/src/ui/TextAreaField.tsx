import { useId, type ReactNode, type TextareaHTMLAttributes } from "react";

import styles from "./TextAreaField.module.css";

export interface TextAreaFieldProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: string;
  hint?: ReactNode;
  /** Error message; replaces the helper text and marks the control. */
  error?: string;
}

export function TextAreaField({
  label,
  hint,
  error,
  className,
  maxLength,
  value,
  disabled,
  ...rest
}: TextAreaFieldProps) {
  const id = useId();
  const count = typeof value === "string" ? value.length : 0;
  return (
    <div className={styles.field} data-disabled={disabled ? "true" : undefined}>
      {label ? (
        <label className={styles.label} htmlFor={id}>
          {label}
        </label>
      ) : null}
      <textarea
        id={id}
        className={`${styles.control} ${styles.textarea} ${className ?? ""}`}
        data-error={error ? "true" : undefined}
        aria-invalid={error ? true : undefined}
        aria-describedby={hint || error ? `${id}-help` : undefined}
        maxLength={maxLength}
        value={value}
        disabled={disabled}
        {...rest}
      />
      <div className={styles.textareaFoot}>
        {(error || hint) && (
          <p
            id={`${id}-help`}
            className={`${styles.helper} ${error ? styles.helperError : ""}`}
          >
            {error ?? hint}
          </p>
        )}
        {maxLength ? (
          <span className={styles.counter}>
            {count} / {maxLength}
          </span>
        ) : null}
      </div>
    </div>
  );
}
