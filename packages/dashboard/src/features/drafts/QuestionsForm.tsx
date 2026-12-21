import { useId, useRef, type FormEvent } from "react";

import { Icon } from "@teachonce/shared";

import { Button } from "@/components/ui";
import fieldStyles from "@/components/ui/Field.module.css";

import type { AnswerValue, DraftQuestion } from "./api";
import styles from "./Drafts.module.css";

/** What the person has typed or picked, per question id. Always text or a list. */
export type FormValues = Record<string, string | string[]>;
export type FormErrors = Record<string, string>;

const isOptional = (q: DraftQuestion) => q.required === false;

function present(q: DraftQuestion, v: string | string[] | undefined): boolean {
  if (q.answerType === "multi_select") return Array.isArray(v) && v.length > 0;
  return typeof v === "string" && v.trim() !== "";
}

/** Returns one problem per question that cannot be sent yet, in plain words. */
export function validate(questions: DraftQuestion[], values: FormValues): FormErrors {
  const errors: FormErrors = {};
  for (const q of questions) {
    const v = values[q.id];
    if (!present(q, v)) {
      if (isOptional(q)) continue;
      errors[q.id] =
        q.answerType === "boolean"
          ? "Choose Yes or No."
          : q.answerType === "multi_select"
            ? "Choose at least one."
            : q.answerType === "single_select" || (q.answerType === "connection" && q.options?.length)
              ? "Choose one of the options."
              : "Please answer this question.";
      continue;
    }
    if (q.answerType === "number" && !Number.isFinite(Number(String(v).trim().replace(",", ".")))) {
      errors[q.id] = "Enter a number, for example 5.";
    }
  }
  return errors;
}

export function toAnswers(questions: DraftQuestion[], values: FormValues): AnswerValue[] {
  const out: AnswerValue[] = [];
  for (const q of questions) {
    const v = values[q.id];
    if (!present(q, v)) continue;
    switch (q.answerType) {
      case "number":
        out.push({ questionId: q.id, value: Number(String(v).trim().replace(",", ".")) });
        break;
      case "boolean":
        out.push({ questionId: q.id, value: v === "yes" });
        break;
      case "multi_select":
        out.push({ questionId: q.id, value: v as string[] });
        break;
      default:
        out.push({ questionId: q.id, value: String(v).trim() });
    }
  }
  return out;
}

/** The suggestion in the same shape the form keeps, or null when there is none. */
function suggestionValue(q: DraftQuestion): string | string[] | null {
  const s = q.suggestedAnswer;
  if (s === undefined || s === null || s === "") return null;
  if (q.answerType === "boolean") return typeof s === "boolean" ? (s ? "yes" : "no") : null;
  if (q.answerType === "multi_select") return Array.isArray(s) && s.length ? s.map(String) : null;
  if (Array.isArray(s) || typeof s === "object") return null;
  return String(s);
}

const show = (q: DraftQuestion, v: string | string[]) =>
  q.answerType === "boolean" ? (v === "yes" ? "Yes" : "No") : Array.isArray(v) ? v.join(", ") : v;

const same = (a: string | string[] | undefined, b: string | string[]) =>
  Array.isArray(b)
    ? Array.isArray(a) && a.length === b.length && b.every((x) => a.includes(x))
    : a === b;

interface Props {
  questions: DraftQuestion[];
  values: FormValues;
  errors: FormErrors;
  /** Message above the form: a rejected answer or a failed send. */
  problem: string | null;
  busy: boolean;
  onChange: (id: string, value: string | string[]) => void;
  onSubmit: () => void;
}

export function QuestionsForm({ questions, values, errors, problem, busy, onChange, onSubmit }: Props) {
  const form = useRef<HTMLFormElement>(null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSubmit();
  };
  return (
    <form ref={form} noValidate onSubmit={submit} className={styles.form} aria-label="Questions">
      {problem && (
        <p role="alert" className={styles.problem}>
          <Icon name="info" size={16} />
          <span>{problem}</span>
        </p>
      )}
      {questions.map((q, i) => (
        <Question
          key={q.id}
          q={q}
          index={i + 1}
          value={values[q.id]}
          error={errors[q.id]}
          disabled={busy}
          onChange={(v) => onChange(q.id, v)}
        />
      ))}
      <div className={styles.actions}>
        <Button type="submit" variant="primary" size="lg" disabled={busy}>
          {busy ? "Sending…" : "Send my answers"}
        </Button>
      </div>
    </form>
  );
}

interface QProps {
  q: DraftQuestion;
  index: number;
  value: string | string[] | undefined;
  error?: string;
  disabled: boolean;
  onChange: (v: string | string[]) => void;
}

function Question({ q, index, value, error, disabled, onChange }: QProps) {
  const id = useId();
  const reasonId = `${id}-reason`;
  const errorId = `${id}-error`;
  const describedBy = [error ? errorId : "", q.reason ? reasonId : ""].filter(Boolean).join(" ") || undefined;
  const label = `${index}. ${q.text}${isOptional(q) ? " (optional)" : ""}`;
  const options = q.options ?? [];
  const sug = suggestionValue(q);
  const current = value ?? (q.answerType === "multi_select" ? [] : "");

  const common = {
    "aria-invalid": error ? true : undefined,
    "aria-describedby": describedBy,
    "aria-required": isOptional(q) ? undefined : true,
    disabled,
    "data-error": error ? "true" : undefined,
  } as const;

  let control;
  if (q.answerType === "boolean") {
    control = (
      <fieldset className={styles.choices} aria-invalid={error ? true : undefined} aria-describedby={describedBy} disabled={disabled}>
        <legend className={fieldStyles.label}>{label}</legend>
        {(["yes", "no"] as const).map((v) => (
          <label key={v} className={styles.choice}>
            <input
              type="radio"
              name={id}
              checked={current === v}
              onChange={() => onChange(v)}
              aria-invalid={error ? true : undefined}
            />
            <span>{v === "yes" ? "Yes" : "No"}</span>
          </label>
        ))}
      </fieldset>
    );
  } else if (q.answerType === "multi_select") {
    const picked = current as string[];
    control = (
      <fieldset className={styles.choices} aria-invalid={error ? true : undefined} aria-describedby={describedBy} disabled={disabled}>
        <legend className={fieldStyles.label}>{label}</legend>
        {options.map((o) => (
          <label key={o} className={styles.choice}>
            <input
              type="checkbox"
              checked={picked.includes(o)}
              onChange={(e) => onChange(e.target.checked ? [...picked, o] : picked.filter((x) => x !== o))}
              aria-invalid={error ? true : undefined}
            />
            <span>{o}</span>
          </label>
        ))}
      </fieldset>
    );
  } else if (q.answerType === "single_select" || (q.answerType === "connection" && options.length > 0)) {
    control = (
      <div className={fieldStyles.field}>
        <label className={fieldStyles.label} htmlFor={id}>
          {label}
        </label>
        <div className={fieldStyles.selectWrap}>
          <select
            id={id}
            className={fieldStyles.control}
            value={current as string}
            onChange={(e) => onChange(e.target.value)}
            {...common}
          >
            <option value="">Choose…</option>
            {options.map((o) => (
              <option key={o} value={o}>
                {o}
              </option>
            ))}
          </select>
          <Icon name="chevron-down" size={16} className={fieldStyles.selectIcon} />
        </div>
      </div>
    );
  } else {
    control = (
      <div className={fieldStyles.field}>
        <label className={fieldStyles.label} htmlFor={id}>
          {label}
        </label>
        <input
          id={id}
          className={fieldStyles.control}
          type="text"
          inputMode={q.answerType === "number" ? "decimal" : undefined}
          autoComplete="off"
          value={current as string}
          onChange={(e) => onChange(e.target.value)}
          {...common}
        />
      </div>
    );
  }

  return (
    <div className={styles.question} data-invalid={error ? "true" : undefined}>
      {control}
      {error && (
        <p id={errorId} className={`${fieldStyles.helper} ${fieldStyles.helperError}`}>
          {error}
        </p>
      )}
      {q.reason && (
        <p id={reasonId} className={styles.reason}>
          {q.reason}
        </p>
      )}
      {sug !== null && !same(value, sug) && (
        <p className={styles.suggestion}>
          <span>
            Suggestion: <strong>{show(q, sug)}</strong>
          </span>
          <Button size="sm" variant="secondary" disabled={disabled} onClick={() => onChange(sug)}>
            Use this
          </Button>
        </p>
      )}
    </div>
  );
}
