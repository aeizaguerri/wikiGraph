// A preview is the whole Graph so far, megabytes at the node cap, and every
// progress event asks for one. Keep one request in flight, start the next at
// least PREVIEW_INTERVAL_MS after the last one ended, and fold the asks that
// arrive in between into that next request.
export const PREVIEW_INTERVAL_MS = 2000;

export function previewLoader(load) {
  let phase = "idle"; // idle | waiting | loading
  let again = false;
  let lastEnded = -Infinity;
  const run = async () => {
    phase = "loading";
    try {
      await load();
    } catch {
      // The next progress event or poll asks again.
    } finally {
      lastEnded = Date.now();
      phase = "idle";
      if (again) {
        again = false;
        request();
      }
    }
  };
  const request = () => {
    if (phase === "loading") again = true;
    if (phase !== "idle") return;
    phase = "waiting";
    setTimeout(run, Math.max(0, lastEnded + PREVIEW_INTERVAL_MS - Date.now()));
  };
  return request;
}
