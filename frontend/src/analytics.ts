type EventName =
  | "visit"
  | "search"
  | "zero_results"
  | "repository_click"
  | "recommendation_impression"
  | "recommendation_click"
  | "similar"
  | "contribution_open"
  | "good_first_issue"
  | "help_wanted";

type Event = {
  event: EventName;
  repository_id?: number;
  position?: number;
  variant?: string;
  feature_snapshot?: string;
  section?: string;
};
const pending: Event[] = [];
let timer = 0;

export function discardEvents() {
  pending.length = 0;
  window.clearTimeout(timer);
  timer = 0;
}

function flush() {
  if (!pending.length) return;
  const body = JSON.stringify({ events: pending });
  discardEvents();
  void fetch("/api/events", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Requested-With": "fetch" },
    keepalive: true,
    body,
  }).catch(() => {});
}

// Best effort, with no persistent client queue, URLs, queries or user identifiers.
export function track(
  event: EventName,
  repository_id?: number,
  position?: number,
  meta?: { variant?: string | null; feature_snapshot?: string | null; section?: string | null },
) {
  const payload: Event = { event, repository_id, position };
  if (meta?.variant) payload.variant = meta.variant;
  if (meta?.feature_snapshot) payload.feature_snapshot = meta.feature_snapshot;
  if (meta?.section) payload.section = meta.section;
  pending.push(payload);
  if (pending.length >= 30) flush();
  else if (!timer) timer = window.setTimeout(flush, 100);
}

window.addEventListener("pagehide", flush);
