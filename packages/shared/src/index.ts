export * from "./types";
export { Icon, type IconName, type IconProps } from "./components/Icon";
export {
  SessionRecorder,
  PRIVACY_DEFAULTS,
  isPasswordInput,
  maskInputFn,
} from "./recorder/SessionRecorder";
export {
  OUTSIDE_CONTROL_ID,
  RRWEB_EVENT_CUSTOM,
  RRWEB_EVENT_FULL_SNAPSHOT,
  RRWEB_EVENT_INCREMENTAL,
  RRWEB_EVENT_META,
  RRWEB_INC_INPUT,
  RRWEB_INC_MOUSE_INTERACTION,
  RRWEB_INC_MUTATION,
  RRWEB_INC_VIEWPORT_RESIZE,
  RRWEB_MOUSE_CLICK,
  RRWEB_NODE_DOCUMENT,
  RRWEB_NODE_ELEMENT,
  RRWEB_NODE_TEXT,
  aspectRatiosMatch,
  cleanMultiStreamSession,
  cleanRecordedSession,
  computeLabelsByPhaseFromExtracted,
  computeMultiStreamMaskDrops,
  extractCleanedMultiStreamRecording,
  extractCleanedRecording,
  findViewportAtTimestamp,
  toOrigin,
  type LabelsByPhase,
  type MultiStreamExtractOptions,
  type MultiStreamExtractResult,
  type PageRecord,
  type ViewportSize,
} from "./redaction/scrub";
export {
  JPEG_QUALITY,
  MAX_IMAGE_WIDTH,
  cleanMultiStreamSessionInBrowser,
  cleanRecordedSessionInBrowser,
  computeVisibleLabelsByPhaseMultiStreamInBrowser,
  computeVisibleLabelsInBrowser,
  computeVisibleLabelsMultiStreamInBrowser,
  getImageSize,
  inspectMaskedControlsAtCapture,
  processCaptureImage,
} from "./redaction/dom";
export { Button, type ButtonProps } from "./ui/Button";
export { TextAreaField, type TextAreaFieldProps } from "./ui/TextAreaField";
export {
  StatusDot,
  StatusPill,
  type BadgeTone,
  type StatusPillProps,
} from "./ui/StatusPill";
export { useFocusTrap } from "./ui/useFocusTrap";
export {
  EvidenceThumbnail,
  type EvidenceThumbnailProps,
} from "./ui/EvidenceThumbnail";
export {
  EvidenceInspector,
  type EvidenceInspectorProps,
  type InspectorMode,
} from "./ui/EvidenceInspector";
