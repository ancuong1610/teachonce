import type { ReactNode, SVGProps } from "react";

/*
 * Small hand-rolled icon set (stroke style, 24px grid) so the frontend keeps
 * zero UI dependencies. Add glyphs here as screens need them.
 */

export type IconName =
  | "scissors"
  | "camera"
  | "stop"
  | "play"
  | "check"
  | "check-circle"
  | "clock"
  | "flask"
  | "search"
  | "plus"
  | "minus"
  | "ellipsis"
  | "chevron-left"
  | "chevron-right"
  | "chevron-down"
  | "arrow-left"
  | "arrow-right"
  | "close"
  | "external-link"
  | "sparkle"
  | "shield-check"
  | "refresh"
  | "pencil"
  | "record"
  | "user-plus"
  | "table"
  | "mail"
  | "bot"
  | "cursor"
  | "browser"
  | "send"
  | "image"
  | "info"
  | "lock";

const PATHS: Record<IconName, ReactNode> = {
  scissors: (
    <>
      <circle cx="6" cy="6" r="2.6" />
      <circle cx="6" cy="18" r="2.6" />
      <path d="M8.2 7.8 20 18M8.2 16.2 20 6" />
    </>
  ),
  camera: (
    <>
      <path d="M4 8.5A1.5 1.5 0 0 1 5.5 7h1.7l1-1.6a1.5 1.5 0 0 1 1.3-.7h3a1.5 1.5 0 0 1 1.3.7l1 1.6h1.7A1.5 1.5 0 0 1 20 8.5v8A1.5 1.5 0 0 1 18.5 18h-13A1.5 1.5 0 0 1 4 16.5Z" />
      <circle cx="12" cy="12" r="3.1" />
    </>
  ),
  stop: <rect x="6" y="6" width="12" height="12" rx="2.4" />,
  play: <path d="M8 5.5v13l11-6.5Z" />,
  check: <path d="M5 12.5 10 17 19 7" />,
  "check-circle": (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M8.5 12.3 11 14.8 15.8 9.5" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 2" />
    </>
  ),
  flask: (
    <>
      <path d="M9 3h6M10 3v6l-4.6 8.3A2 2 0 0 0 7.2 21h9.6a2 2 0 0 0 1.8-3.7L14 9V3" />
      <path d="M8 15h8" />
    </>
  ),
  search: (
    <>
      <circle cx="11" cy="11" r="6.5" />
      <path d="m16 16 4.5 4.5" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
  minus: <path d="M5 12h14" />,
  ellipsis: (
    <>
      <circle cx="6" cy="12" r="1.4" fill="currentColor" stroke="none" />
      <circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none" />
      <circle cx="18" cy="12" r="1.4" fill="currentColor" stroke="none" />
    </>
  ),
  "chevron-left": <path d="M14.5 6 9 12l5.5 6" />,
  "chevron-right": <path d="M9.5 6 15 12l-5.5 6" />,
  "chevron-down": <path d="M6 9.5 12 15l6-5.5" />,
  "arrow-left": <path d="M11 5 4 12l7 7M4 12h16" />,
  "arrow-right": <path d="M13 5l7 7-7 7M20 12H4" />,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  "external-link": (
    <>
      <path d="M14 5h5v5" />
      <path d="M19 5l-8 8" />
      <path d="M18 13.5V19a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h5.5" />
    </>
  ),
  sparkle: (
    <path d="M12 3.5c.6 3.9 1.6 4.9 5.5 5.5-3.9.6-4.9 1.6-5.5 5.5-.6-3.9-1.6-4.9-5.5-5.5 3.9-.6 4.9-1.6 5.5-5.5ZM18.5 14c.3 1.9.8 2.4 2.7 2.7-1.9.3-2.4.8-2.7 2.7-.3-1.9-.8-2.4-2.7-2.7 1.9-.3 2.4-.8 2.7-2.7Z" />
  ),
  "shield-check": (
    <>
      <path d="M12 3.5 19 6v5c0 4.5-2.8 7.6-7 9.5-4.2-1.9-7-5-7-9.5V6Z" />
      <path d="M8.8 11.8 11 14l4-4.5" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 11a8 8 0 0 0-13.7-4.4L4 9" />
      <path d="M4 4v5h5" />
      <path d="M4 13a8 8 0 0 0 13.7 4.4L20 15" />
      <path d="M20 20v-5h-5" />
    </>
  ),
  pencil: (
    <>
      <path d="M4 20h4L19 9l-4-4L4 16Z" />
      <path d="M14 6l4 4" />
    </>
  ),
  record: <circle cx="12" cy="12" r="5" fill="currentColor" stroke="none" />,
  "user-plus": (
    <>
      <circle cx="10" cy="8" r="3.5" />
      <path d="M4 19c0-3.3 2.7-5.5 6-5.5s6 2.2 6 5.5" />
      <path d="M18 8v6M15 11h6" />
    </>
  ),
  table: (
    <>
      <rect x="4" y="5" width="16" height="14" rx="2" />
      <path d="M4 10h16M4 14.5h16M10 5v14" />
    </>
  ),
  cursor: <path d="M5.5 3.5 19 11.2l-6.1 1.4-2.6 5.8Z" />,
  browser: (
    <>
      <rect x="3.5" y="5" width="17" height="14" rx="2.5" />
      <path d="M3.5 9.5h17" />
      <circle cx="6.6" cy="7.2" r="0.7" fill="currentColor" stroke="none" />
      <circle cx="8.9" cy="7.2" r="0.7" fill="currentColor" stroke="none" />
    </>
  ),
  send: <path d="M20 4 3.5 10.4l6.4 2.6 2.6 6.4Z" />,
  mail: (
    <>
      <rect x="3.5" y="5.5" width="17" height="13" rx="2" />
      <path d="m4 7 8 6 8-6" />
    </>
  ),
  bot: (
    <>
      <rect x="5" y="8" width="14" height="11" rx="3" />
      <path d="M12 4v4M9 13h.01M15 13h.01M3.5 12v3M20.5 12v3" />
    </>
  ),
  image: (
    <>
      <rect x="4" y="5" width="16" height="14" rx="2" />
      <circle cx="9" cy="10" r="1.6" />
      <path d="m5 17 4.5-4.5L13 16l3-3 3 3" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 11v5" />
      <circle cx="12" cy="8" r="1" fill="currentColor" stroke="none" />
    </>
  ),
  lock: (
    <>
      <rect x="5" y="11" width="14" height="9" rx="2" />
      <path d="M8 11V8a4 4 0 0 1 8 0v3" />
    </>
  ),
};

export interface IconProps extends Omit<SVGProps<SVGSVGElement>, "name"> {
  name: IconName;
  size?: number;
}

export function Icon({ name, size = 18, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {PATHS[name]}
    </svg>
  );
}
