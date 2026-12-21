// What each graph status means on screen. `watch`: the view keeps listening
// for progress. `partial`: it has a graph in progress to show.
export const RUN_STATUS = {
  running: { label: "Building", tone: "live", canResume: false, watch: true, partial: true, note: "you can close this tab" },
  overload_waiting: { label: "Waiting", tone: "warn", canResume: false, watch: false, partial: true, note: "Wikimedia is busy" },
  recoverable: { label: "Interrupted", tone: "error", canResume: true, watch: false, partial: true, note: "stopped before it finished" },
  failed: { label: "Failed", tone: "error", canResume: false, watch: false, partial: false, note: "no graph was made" },
  expired: { label: "Expired", tone: "error", canResume: false, watch: false, partial: false, note: "this graph is no longer available" },
  completed: { label: "Ready", tone: "done", canResume: false, watch: false, partial: false, note: null },
};

export const formatCount = (n) => n.toLocaleString("en-US");

// The one status line under the graph title. Counts the API has not given
// stay out of it.
// graph = { status, crawled?, discovered?, truncated?, error? }
export function statusLine({ status, crawled, discovered, truncated, error }) {
  const entry = RUN_STATUS[status];
  const ready = status === "completed";
  const parts = [];
  const noun = crawled === 1 ? "article crawled" : "articles crawled";
  if (crawled != null) parts.push(`${formatCount(crawled)} ${ready ? noun : "crawled"}`);
  if (discovered != null) parts.push(`${formatCount(discovered)} found`);
  if (ready && truncated) parts.push("partial, node cap reached");
  const note = error ?? entry.note;
  if (note) parts.push(note);
  return { label: entry.label, tone: entry.tone, canResume: entry.canResume, text: parts.join(" · ") };
}
