import { useId, useRef, type FormEvent } from "react";

import { Icon } from "@teachonce/shared";

import { Button } from "@/components/ui";
import fieldStyles from "@/components/ui/Field.module.css";

import type { AnswerValue, DraftQuestion, OptionValue } from "./api";
import styles from "./Drafts.module.css";

/** What the person has typed or picked, per question id. Always text or a list. */
export type FormValues = Record<string, string | string[]>;
export type FormErrors = Record<string, string>;

const isOptional = (q: DraftQuestion) => q.required === false;

const optionKey = (o: unknown) => String(o);

function resolveOption(q: DraftQuestion, key: string): OptionValue {
  const match = (q.options ?? []).find((o) => optionKey(o) === key);
  return match !== undefined ? match : key;
}

function parseNumber(
  raw: string,
): { ok: true; value: number } | { ok: false; reason: "ambiguous" | "invalid" } {
  const s = raw.trim();
  if (!s) return { ok: false, reason: "invalid" };
  if (
    (s.includes(",") && s.includes(".")) ||
    /^[+-]?\d{1,3}(,\d{3})+([.,]\d+)?$/.test(s) ||
    /^[+-]?\d{1,3}(\.\d{3})+(,\d+)?$/.test(s) ||
    /^[+-]?\d+,\d{3}$/.test(s)
  ) {
    return { ok: false, reason: "ambiguous" };
  }
  if (!/^[+-]?(\d+([.,]\d+)?|[.,]\d+)$/.test(s)) {
    return { ok: false, reason: "invalid" };
  }
  const n = Number(s.replace(",", "."));
  if (!Number.isFinite(n)) return { ok: false, reason: "invalid" };
  return { ok: true, value: n };
}

function present(q: DraftQuestion, v: string | string[] | undefined): boolean {
  if (q.answerType === "multi_select") return Array.isArray(v) && v.length > 0;
  return typeof v === "string" && v.trim() !== "";
}

/* The server refuses anything else here, without saying which answer it was. */
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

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
    if (q.id.endsWith("summary_email") && !EMAIL.test(String(v).trim())) {
      errors[q.id] = "Enter an email address, like name@example.com.";
    }
    if (q.answerType === "number") {
      const parsed = parseNumber(String(v));
      if (!parsed.ok) {
        errors[q.id] =
          parsed.reason === "ambiguous"
            ? "Write this number without thousands separators, for example 1000 or 2.5."
            : "Enter a number, for example 5.";
      }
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
      case "number": {
        const parsed = parseNumber(String(v));
        if (parsed.ok) out.push({ questionId: q.id, value: parsed.value });
        break;
      }
      case "boolean":
        out.push({ questionId: q.id, value: v === "yes" });
        break;
      case "multi_select":
        out.push({
          questionId: q.id,
          value: (v as string[]).map((key) => resolveOption(q, key)),
        });
        break;
      case "single_select":
      case "connection":
        out.push({
          questionId: q.id,
          value: q.options?.length ? resolveOption(q, String(v)) : String(v).trim(),
        });
        break;
      default:
        out.push({ questionId: q.id, value: String(v).trim() });
    }
  }
  return out;
}

/** The suggestion in the same shape the form keeps, or null when there is none. */
export function suggestionValue(q: DraftQuestion): string | string[] | null {
  const s = q.suggestedAnswer;
  if (s === undefined || s === null || s === "") return null;
  if (q.answerType === "boolean") return typeof s === "boolean" ? (s ? "yes" : "no") : null;
  if (q.answerType === "multi_select") {
    if (!Array.isArray(s) || s.length === 0) return null;
    const allowed = new Set((q.options ?? []).map(optionKey));
    const valid = [...new Set(s.map(optionKey).filter((x) => allowed.has(x)))];
    return valid.length > 0 ? valid : null;
  }
  if (q.answerType === "single_select" || (q.answerType === "connection" && q.options?.length)) {
    if (Array.isArray(s) || typeof s === "object") return null;
    const key = optionKey(s);
    const allowed = new Set((q.options ?? []).map(optionKey));
    return allowed.has(key) ? key : null;
  }
  if (Array.isArray(s) || typeof s === "object") return null;
  return String(s);
}

const show = (q: DraftQuestion, v: string | string[]) =>
  q.answerType === "boolean" ? (v === "yes" ? "Yes" : "No") : Array.isArray(v) ? v.join(", ") : v;

function formatCurrentAnswer(q: DraftQuestion): string | null {
  const c = q.currentAnswer;
  if (c === undefined || c === null || c === "") return null;
  if (q.answerType === "boolean") {
    if (typeof c === "boolean") return c ? "Yes" : "No";
    if (c === "yes" || c === "no") return c === "yes" ? "Yes" : "No";
  }
  if (Array.isArray(c)) return c.length > 0 ? c.map(String).join(", ") : null;
  if (typeof c === "object") return null;
  return String(c);
}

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
  secondaryAction?: { label: string; onClick: () => void };
  onChange: (id: string, value: string | string[]) => void;
  onSubmit: () => void;
}

export function QuestionsForm({
  questions,
  values,
  errors,
  problem,
  busy,
  secondaryAction,
  onChange,
  onSubmit,
}: Props) {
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
          {busy ? "Sending…" : "Confirm and continue"}
        </Button>
        {secondaryAction && (
          <Button type="button" size="lg" disabled={busy} onClick={secondaryAction.onClick}>
            {secondaryAction.label}
          </Button>
        )}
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
  const controlRef = useRef<HTMLInputElement | HTMLSelectElement | null>(null);
  const reasonId = `${id}-reason`;
  const errorId = `${id}-error`;
  const nowId = `${id}-now`;
  const nowText = formatCurrentAnswer(q);
  const describedBy =
    [error ? errorId : "", nowText ? nowId : "", q.reason ? reasonId : ""].filter(Boolean).join(" ") ||
    undefined;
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

  const nowEl = nowText ? (
    <p id={nowId} className={styles.currentAnswer}>
      Now: {nowText}
    </p>
  ) : null;

  let control;
  if (q.answerType === "boolean") {
    const focusTarget = sug === "no" ? "no" : "yes";
    control = (
      <fieldset className={styles.choices} aria-invalid={error ? true : undefined} aria-describedby={describedBy} disabled={disabled}>
        <legend className={fieldStyles.label}>{label}</legend>
        {nowEl}
        {(["yes", "no"] as const).map((v) => (
          <label key={v} className={styles.choice}>
            <input
              ref={v === focusTarget ? (controlRef as React.RefObject<HTMLInputElement | null>) : undefined}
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
    const firstSugKey = Array.isArray(sug) ? sug[0] : undefined;
    const focusKey = firstSugKey ?? (options.length > 0 ? optionKey(options[0]) : undefined);
    control = (
      <fieldset className={styles.choices} aria-invalid={error ? true : undefined} aria-describedby={describedBy} disabled={disabled}>
        <legend className={fieldStyles.label}>{label}</legend>
        {nowEl}
        {options.map((o) => {
          const key = optionKey(o);
          return (
            <label key={key} className={styles.choice}>
              <input
                ref={key === focusKey ? (controlRef as React.RefObject<HTMLInputElement | null>) : undefined}
                type="checkbox"
                checked={picked.includes(key)}
                onChange={(e) => onChange(e.target.checked ? [...picked, key] : picked.filter((x) => x !== key))}
                aria-invalid={error ? true : undefined}
              />
              <span>{key}</span>
            </label>
          );
        })}
      </fieldset>
    );
  } else if (q.answerType === "single_select" || (q.answerType === "connection" && options.length > 0)) {
    control = (
      <div className={fieldStyles.field}>
        <label className={fieldStyles.label} htmlFor={id}>
          {label}
        </label>
        {nowEl}
        <div className={fieldStyles.selectWrap}>
          <select
            ref={controlRef as React.RefObject<HTMLSelectElement | null>}
            id={id}
            className={fieldStyles.control}
            value={current as string}
            onChange={(e) => onChange(e.target.value)}
            {...common}
          >
            <option value="">Choose…</option>
            {options.map((o) => {
              const key = optionKey(o);
              return (
                <option key={key} value={key}>
                  {key}
                </option>
              );
            })}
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
        {nowEl}
        <input
          ref={controlRef as React.RefObject<HTMLInputElement | null>}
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
      {sug !== null && same(value, sug) && (
        <p className={styles.suggestion}>
          <span>Suggested by TeachOnce. Change it if it is not right.</span>
        </p>
      )}
      {sug !== null && !same(value, sug) && (
        <p className={styles.suggestion}>
          <span>
            Suggestion: <strong>{show(q, sug)}</strong>
          </span>
          <Button
            size="sm"
            variant="secondary"
            disabled={disabled}
            onClick={() => {
              onChange(sug);
              controlRef.current?.focus();
            }}
          >
            Use the suggestion
          </Button>
        </p>
      )}
    </div>
  );
}
