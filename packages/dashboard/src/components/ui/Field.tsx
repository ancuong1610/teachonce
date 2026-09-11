import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes, TextareaHTMLAttributes } from "react";
import { useId } from "react";

import { Icon } from "@teachonce/shared";
import styles from "./Field.module.css";

interface BaseProps {
  label?: string;
  hint?: ReactNode;
}

export function TextField({
  label,
  hint,
  className,
  ...rest
}: BaseProps & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <div className={styles.field}>
      {label ? (
        <label className={styles.label} htmlFor={id}>
          {label}
        </label>
      ) : null}
      <input id={id} className={`${styles.control} ${className ?? ""}`} {...rest} />
      {hint && <p className={styles.hint}>{hint}</p>}
    </div>
  );
}

export function SelectField({
  label,
  hint,
  children,
  className,
  ...rest
}: BaseProps & SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId();
  return (
    <div className={styles.field}>
      {label ? (
        <label className={styles.label} htmlFor={id}>
          {label}
        </label>
      ) : null}
      <div className={styles.selectWrap}>
        <select id={id} className={`${styles.control} ${className ?? ""}`} {...rest}>
          {children}
        </select>
        <Icon name="chevron-down" size={16} className={styles.selectIcon} />
      </div>
      {hint && <p className={styles.hint}>{hint}</p>}
    </div>
  );
}

export function TextAreaField({
  label,
  hint,
  className,
  maxLength,
  value,
  ...rest
}: BaseProps & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const id = useId();
  const count = typeof value === "string" ? value.length : 0;
  return (
    <div className={styles.field}>
      {label ? (
        <label className={styles.label} htmlFor={id}>
          {label}
        </label>
      ) : null}
      <textarea
        id={id}
        className={`${styles.control} ${styles.textarea} ${className ?? ""}`}
        maxLength={maxLength}
        value={value}
        {...rest}
      />
      <div className={styles.textareaFoot}>
        {hint && <p className={styles.hint}>{hint}</p>}
        {maxLength ? (
          <span className={styles.counter}>
            {count} / {maxLength}
          </span>
        ) : null}
      </div>
    </div>
  );
}
