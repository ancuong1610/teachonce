import type { InputHTMLAttributes } from "react";
import { useId } from "react";

import { Icon } from "@teachonce/shared";
import styles from "./SearchInput.module.css";

export function SearchInput({
  className,
  id,
  name,
  ...rest
}: InputHTMLAttributes<HTMLInputElement>) {
  // A search box still needs an id/name so assistive tech can label it and the
  // browser stops warning about an unidentified form field.
  const autoId = useId();
  return (
    <div className={`${styles.wrap} ${className ?? ""}`}>
      <Icon name="search" size={16} className={styles.icon} />
      <input
        type="search"
        id={id ?? autoId}
        name={name ?? "search"}
        className={styles.input}
        {...rest}
      />
    </div>
  );
}
