import type {
  InputHTMLAttributes,
  ReactNode,
  SelectHTMLAttributes,
  TextareaHTMLAttributes,
} from "react";
import { useId } from "react";

import { Icon } from "@teachonce/shared";
import styles from "./Field.module.css";

/*
 * Figma page 02 — Text Input 16:62 (6 states), Textarea 17:57 (5 states, no
 * Hover), Select 18:81 (7 states, adds Open + Selected).
 *
 * Filled / Selected are not props: a field is filled when it has a value, so
 * the browser already knows. Hover, Focus, Open and Disabled are CSS/native.
 * That leaves `error` as the only state worth lifting into the API.
 *
 * `error` is the message, not a boolean, on purpose: 195:5 says state is never
 * communicated by colour alone, and a red border is still colour alone. Typing
 * it this way makes an error state without text unrepresentable — the red
 * border, the message, `aria-invalid` and `aria-describedby` always ship
 * together. All three Error variants (16:52 / 17:47 / 18:67) render an error
 * line in the design too, so this matches the file rather than adding to it.
 */
interface BaseProps {
  label?: string;
  hint?: ReactNode;
  /** Error message; replaces the helper text and marks the control. */
  error?: string;
}

export function TextField({
  label,
  hint,
  error,
  className,
  disabled,
  ...rest
}: BaseProps & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <div className={styles.field} data-disabled={disabled ? "true" : undefined}>
      {label ? (
        <label className={styles.label} htmlFor={id}>
          {label}
        </label>
      ) : null}
      <input
        id={id}
        className={`${styles.control} ${className ?? ""}`}
        data-error={error ? "true" : undefined}
        aria-invalid={error ? true : undefined}
        aria-describedby={hint || error ? `${id}-help` : undefined}
        disabled={disabled}
        {...rest}
      />
      {(error || hint) && (
        <p
          id={`${id}-help`}
          className={`${styles.helper} ${error ? styles.helperError : ""}`}
        >
          {error ?? hint}
        </p>
      )}
    </div>
  );
}

export function SelectField({
  label,
  hint,
  error,
  children,
  className,
  disabled,
  ...rest
}: BaseProps & SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId();
  return (
    <div className={styles.field} data-disabled={disabled ? "true" : undefined}>
      {label ? (
        <label className={styles.label} htmlFor={id}>
          {label}
        </label>
      ) : null}
      <div className={styles.selectWrap}>
        <select
          id={id}
          className={`${styles.control} ${className ?? ""}`}
          data-error={error ? "true" : undefined}
          aria-invalid={error ? true : undefined}
          aria-describedby={hint || error ? `${id}-help` : undefined}
          disabled={disabled}
          {...rest}
        >
          {children}
        </select>
        <Icon name="chevron-down" size={16} className={styles.selectIcon} />
      </div>
      {(error || hint) && (
        <p
          id={`${id}-help`}
          className={`${styles.helper} ${error ? styles.helperError : ""}`}
        >
          {error ?? hint}
        </p>
      )}
    </div>
  );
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
}: BaseProps & TextareaHTMLAttributes<HTMLTextAreaElement>) {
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
