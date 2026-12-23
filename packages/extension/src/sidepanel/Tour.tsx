import {
  createContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { Button, Icon, type RecorderState, type SendState } from "@teachonce/shared";

import {
  SAVED_SESSION_ID_KEY,
  SEND_STATE_STORAGE_KEY,
  STATE_STORAGE_KEY,
  TOUR_SEEN_STORAGE_KEY,
} from "../config";

/** Lets any panel header reopen the tour. Null while recording. */
export const TourContext = createContext<(() => void) | null>(null);

const PAGES: { title: string; body: string; picture: ReactNode }[] = [
  {
    title: "Record your task",
    body: "Press Start recording, then do the task the way you always do it.",
    picture: (
      <span className="tour__pill">
        <Icon name="record" size={14} /> Start recording
      </span>
    ),
  },
  {
    title: "Stop when you are done",
    body: "A toolbar sits at the top of the page. Press New step at each new part, and Stop at the end.",
    picture: (
      <span className="tour__bar">
        <span>
          <Icon name="scissors" size={13} /> New step
        </span>
        <span className="tour__pill">
          <Icon name="stop" size={12} /> Stop
        </span>
      </span>
    ),
  },
  {
    title: "Check your steps",
    body: "Click a step name to change it, so you will recognise each step later.",
    picture: (
      <span className="tour__field">
        Open the invoice email <Icon name="pencil" size={14} />
      </span>
    ),
  },
  {
    title: "Remove anything private",
    body: "Click a picture and drag a box over private details. You can also remove pictures, button names or whole steps.",
    picture: (
      <span className="tour__shot">
        <i />
        <i />
        <b />
      </span>
    ),
  },
  {
    title: "Send when you are happy",
    body: "Nothing is sent until you press Review & send and confirm. Then your workflow library opens.",
    picture: <span className="tour__pill">Review &amp; send</span>,
  },
];

function Tour({ onClose }: { onClose: () => void }) {
  const [page, setPage] = useState(0);
  const ref = useRef<HTMLDialogElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const { title, body, picture } = PAGES[page];
  const last = page === PAGES.length - 1;

  /* A native modal dialog traps focus and closes on Escape by itself. */
  useLayoutEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    /* close() before the node goes away puts focus back where it was. */
    return () => dialog?.close();
  }, []);
  useEffect(() => titleRef.current?.focus(), [page]);

  return (
    <dialog
      ref={ref}
      className="tour"
      aria-labelledby="tour-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
    >
      <div className="tour__top">
        <span>
          {page + 1} of {PAGES.length}
        </span>
        <button type="button" className="sp__textBtn" onClick={onClose}>
          Skip tour
        </button>
      </div>
      <div className="tour__stage" aria-hidden="true">
        {picture}
      </div>
      <h2 id="tour-title" ref={titleRef} tabIndex={-1} className="sp__title">
        {title}
      </h2>
      <p className="tour__body">{body}</p>
      <ol className="tour__dots" aria-hidden="true">
        {PAGES.map((p, i) => (
          <li key={p.title} data-on={i <= page || undefined} />
        ))}
      </ol>
      <div className="tour__actions">
        {page > 0 && (
          <Button size="lg" onClick={() => setPage(page - 1)}>
            Back
          </Button>
        )}
        <Button
          variant="primary"
          size="lg"
          className="tour__next"
          onClick={() => (last ? onClose() : setPage(page + 1))}
        >
          {last ? "Got it" : "Next"}
        </Button>
      </div>
    </dialog>
  );
}

/**
 * Shows the tour, until skipped or finished, while there is no saved recording
 * and the last send did not succeed; and again on request. It never covers a live recording.
 */
export function TourHost({ children }: { children: ReactNode }) {
  const [store, setStore] = useState<Record<string, unknown> | null>(null);
  const [asked, setAsked] = useState(false);

  useEffect(() => {
    const keys = [
      TOUR_SEEN_STORAGE_KEY,
      STATE_STORAGE_KEY,
      SAVED_SESSION_ID_KEY,
      SEND_STATE_STORAGE_KEY,
    ];
    const read = () => void chrome.storage.local.get(keys).then(setStore);
    read();
    const onChange = (changes: Record<string, unknown>, area: string) => {
      if (area === "local" && keys.some((k) => k in changes)) read();
    };
    chrome.storage.onChanged.addListener(onChange);
    return () => chrome.storage.onChanged.removeListener(onChange);
  }, []);

  const state = store?.[STATE_STORAGE_KEY] as RecorderState | undefined;
  const recording = Boolean(state && state.status !== "idle");
  /* A tour asked for earlier must not pop back after the recording. */
  useEffect(() => {
    if (recording) setAsked(false);
  }, [recording]);

  const firstTime =
    store !== null &&
    !store[TOUR_SEEN_STORAGE_KEY] &&
    !store[SAVED_SESSION_ID_KEY] &&
    (store[SEND_STATE_STORAGE_KEY] as SendState | undefined)?.phase !== "sent";

  const close = () => {
    setAsked(false);
    setStore((s) => ({ ...s, [TOUR_SEEN_STORAGE_KEY]: true }));
    void chrome.storage.local.set({ [TOUR_SEEN_STORAGE_KEY]: true });
  };

  return (
    <TourContext.Provider value={recording ? null : () => setAsked(true)}>
      {children}
      {!recording && (asked || firstTime) && <Tour onClose={close} />}
    </TourContext.Provider>
  );
}
