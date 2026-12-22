import { createExperience } from "./experience.js";
import { parseLens } from "./graph-style.js";
import { createLauncher } from "./launcher.js";
import { previewLoader } from "./preview-loader.js";
import { RUN_STATUS, formatCount, statusLine } from "./run-status.js";
import "./style.css";

const $ = (id) => document.getElementById(id);
const container = $("graph");
const title = $("graph-title");
const statusBox = $("graph-status");
const statusLabel = $("graph-status-label");
const statusText = $("graph-status-text");
const resumeButton = $("graph-resume");
const noticeBox = $("notice");
const facts = {
  crawled: $("fact-crawled"),
  found: $("fact-found"),
  links: $("fact-links"),
  communities: $("fact-communities"),
  depth: $("fact-depth"),
};
const lensCommunity = $("lens-community");
const lensLevel = $("lens-level");
const legendList = $("legend");
const selection = $("selection");
const copyButton = $("copy-link");
const copyDone = $("copy-done");

async function errorMessage(response) {
  try {
    const body = await response.json();
    if (body.error && body.error.message) return body.error.message;
  } catch {
    // fall through to the generic message
  }
  return `The request failed (HTTP ${response.status}).`;
}

// The graph on screen, merged from the API's run state, its progress events
// and its graph payloads. A count stays null until the API has given it.
// shown = { runId, seed, depth, status, crawled, discovered, error,
//           links, communities, truncated, notice }
let shown = null;
let experience = null;
let selected = null; // the pinned article's info, from the experience

// Color lens (ticket 10): the choice is URL-expressed (?color=community|level)
// so it is shareable and survives reload. Communities exist only once a graph
// is complete, so until then the graph shows levels.
let chosenLens = parseLens(new URLSearchParams(window.location.search).get("color"));
const shownLens = () => (shown?.status === "completed" ? chosenLens : "level");

function replaceUrl(params) {
  const url = new URL(window.location.href);
  for (const [key, value] of Object.entries(params)) url.searchParams.set(key, value);
  window.history.replaceState(null, "", url);
}

function merge(patch) {
  // Progress events repeat the same counts several times a second.
  if (Object.entries(patch).every(([key, value]) => shown[key] === value)) return;
  Object.assign(shown, patch);
  render();
}

function factValue(value) {
  return value == null ? "—" : formatCount(value);
}

function render() {
  const unavailable = !shown.seed && (shown.notice || shown.status === "expired");
  title.textContent = shown.seed ?? (unavailable ? "Graph unavailable" : "");
  statusBox.hidden = !shown.status;
  if (shown.status) {
    const line = statusLine(shown);
    statusBox.dataset.tone = line.tone;
    statusLabel.textContent = line.label;
    statusText.textContent = line.text ? `· ${line.text}` : "";
    resumeButton.hidden = !line.canResume;
  } else {
    resumeButton.hidden = true;
  }
  noticeBox.hidden = !shown.notice;
  noticeBox.textContent = shown.notice ?? "";

  const complete = shown.status === "completed";
  facts.crawled.textContent = factValue(shown.crawled);
  facts.found.textContent = factValue(shown.discovered);
  facts.links.textContent = factValue(shown.links);
  facts.communities.textContent = complete ? factValue(shown.communities) : "after it finishes";
  facts.depth.textContent = factValue(shown.depth);

  lensCommunity.disabled = !complete;
  const lens = shownLens();
  if (experience && experience.getLens() !== lens) experience.setLens(lens);
  lensCommunity.setAttribute("aria-pressed", String(lens === "community"));
  lensLevel.setAttribute("aria-pressed", String(lens === "level"));
  renderLegend();
  renderSelection();
}

function renderLegend() {
  const entries = experience ? experience.legendData().entries : [];
  legendList.replaceChildren(...entries.map((entry) => {
    const item = document.createElement("li");
    const swatch = document.createElement("span");
    swatch.className = "legend-swatch";
    swatch.style.backgroundColor = entry.color;
    const label = document.createElement("span");
    label.className = "legend-label";
    label.textContent = entry.label;
    const count = document.createElement("span");
    count.className = "legend-count";
    count.textContent = formatCount(entry.count);
    item.append(swatch, label, count);
    return item;
  }));
}

function renderSelection() {
  selection.hidden = !selected;
  if (!selected) return;
  $("selection-title").textContent = selected.title;
  $("selection-level").textContent = String(selected.level);
  $("selection-links").textContent = `${formatCount(selected.degree)} in this graph`;
  // Before a graph is complete every article shares one placeholder community.
  const complete = shown.status === "completed";
  $("selection-community-term").hidden = !complete;
  $("selection-community").hidden = !complete;
  $("selection-swatch").style.backgroundColor = selected.communityColor;
  $("selection-community-name").textContent = selected.communityName;
  $("selection-link").href = selected.url;
}

// Keep the renderer and layout across snapshots of the same graph.
// A different graph gets a fresh experience and selection.
function mountExperience(payload) {
  if (payload.runId !== shown?.runId) return;
  if (experience) {
    experience.update(payload);
  } else {
    experience = createExperience(payload, container, {
      lens: shownLens(),
      onSelection(info) {
        selected = info;
        renderSelection();
      },
    });
    // Handle handed to the headless-browser seam (screen-level assertions).
    window.__wikigraph = experience;
  }
  replaceUrl({ color: chosenLens });
  // The graph itself changed, even when its counts did not.
  Object.assign(shown, {
    seed: payload.seed,
    depth: payload.depth,
    crawled: payload.crawled,
    discovered: payload.discovered,
    links: payload.edges.length,
    communities: payload.communityCount,
    truncated: payload.truncated,
  });
  render();
}

function stateFields(state) {
  return {
    seed: state.seed,
    depth: state.depth,
    status: state.status,
    crawled: state.crawled,
    discovered: state.discovered,
    error: state.error ?? null,
  };
}

async function fetchPreview(runId, isCurrent) {
  if (!isCurrent()) return;
  const response = await fetch(`/api/runs/${runId}/preview`);
  if (!response.ok) return;
  const payload = await response.json();
  if (isCurrent()) mountExperience(payload);
}

// A snapshot answered after its watch stopped is stale: rendering it would
// overwrite the terminal state the watch already showed.
async function refreshRun(runId, isCurrent, loadPreview = () => fetchPreview(runId, isCurrent)) {
  const response = await fetch(`/api/runs/${runId}`);
  if (response.status === 410) {
    const expired = { status: "expired", error: await errorMessage(response) };
    if (isCurrent()) merge(expired);
    return expired;
  }
  if (!response.ok) throw new Error(await errorMessage(response));
  const state = await response.json();
  if (!isCurrent()) return state;
  merge(stateFields(state));
  if (state.status === "completed") {
    const graph = await fetch(`/api/runs/${runId}/graph`);
    if (graph.ok) {
      const payload = await graph.json();
      if (isCurrent()) mountExperience(payload);
    }
  } else if (RUN_STATUS[state.status]?.partial) {
    await loadPreview();
  }
  return state;
}

// SSE is the primary update path; a 1 s snapshot poll covers a lost stream.
let stopWatching = () => {};
function watchRun(runId) {
  stopWatching();
  let stopped = false;
  const source = new EventSource(`/api/runs/${runId}/events`);
  const isCurrent = () => !stopped;
  const graph = shown;
  const requestPreview = previewLoader(() => fetchPreview(runId, isCurrent));
  const stop = () => {
    stopped = true;
    window.clearInterval(poll);
    source.close();
  };
  stopWatching = stop;
  // A terminal event carries no counts: read them back from the API.
  const settle = () => {
    stop();
    refreshRun(runId, () => shown === graph).catch((error) => {
      if (shown === graph) merge({ notice: error.message });
    });
  };
  const poll = window.setInterval(async () => {
    if (stopped) return;
    try {
      const state = await refreshRun(runId, isCurrent, requestPreview);
      if (!RUN_STATUS[state.status]?.watch) stop();
    } catch {
      // The SSE stream remains the primary update path; retry the snapshot.
    }
  }, 1000);
  source.addEventListener("progress", (event) => {
    const progress = JSON.parse(event.data);
    merge({ status: "running", crawled: progress.crawled, discovered: progress.discovered, error: null });
    requestPreview();
  });
  for (const name of ["overload_waiting", "recoverable", "expired", "failed", "completed"]) {
    source.addEventListener(name, settle);
  }
  source.onerror = () => {
    refreshRun(runId, isCurrent, requestPreview).catch(() => {});
  };
}

// Show a graph in place: the column switches to its details, the canvas to
// its nodes. The URL already names it.
async function openRun(runId) {
  stopWatching();
  experience?.destroy();
  experience = null;
  selected = null;
  // A fresh object per opening: requests for an earlier opening, even of the
  // same graph, compare unequal and are dropped.
  shown = { runId, seed: null, depth: null, status: null, crawled: null, discovered: null, error: null, links: null, communities: null, truncated: false, notice: null };
  launcher.showGraph();
  render();
  const graph = shown;
  const isCurrent = () => shown === graph;
  try {
    const state = await refreshRun(runId, isCurrent);
    if (isCurrent() && RUN_STATUS[state.status]?.watch) watchRun(runId);
  } catch (error) {
    if (isCurrent()) merge({ notice: error.message });
  }
}

function navigate(runId) {
  const url = new URL(window.location.href);
  url.searchParams.set("run", runId);
  window.history.pushState(null, "", url);
  openRun(runId);
  title.focus();
}

const launcher = createLauncher($("launch-form"), {
  view: new URLSearchParams(window.location.search).has("run") ? "graph" : "landing",
  async onLaunch(values) {
    const response = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        seed: values.seed,
        depth: values.depth,
        language: values.language,
        nodeCap: values.nodeCap,
      }),
    });
    if (!response.ok) return { error: await errorMessage(response) };
    return { runId: (await response.json()).runId };
  },
  onOpen: navigate,
});

for (const [button, lens] of [
  [lensCommunity, "community"],
  [lensLevel, "level"],
]) {
  button.addEventListener("click", () => {
    chosenLens = lens;
    replaceUrl({ color: lens });
    render();
  });
}

$("selection-close").addEventListener("click", () => experience?.clearSelection());

resumeButton.addEventListener("click", async () => {
  const { runId } = shown;
  resumeButton.disabled = true;
  const response = await fetch(`/api/runs/${runId}/retry`, { method: "POST" });
  resumeButton.disabled = false;
  if (shown.runId !== runId) return;
  if (!response.ok) {
    merge({ notice: await errorMessage(response) });
    return;
  }
  merge({ status: "running", error: null, notice: null });
  watchRun(runId);
});

let copyTimer = 0;
copyButton.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(window.location.href);
    copyDone.textContent = "Copied";
  } catch {
    copyDone.textContent = "Couldn't copy. Copy the address bar instead";
  }
  clearTimeout(copyTimer);
  copyTimer = setTimeout(() => { copyDone.textContent = ""; }, 2000);
});

// Back and forward move between graphs in place; the landing loads fresh.
window.addEventListener("popstate", () => {
  const runId = new URLSearchParams(window.location.search).get("run");
  if (runId) openRun(runId);
  else window.location.reload();
});

const bootRunId = new URLSearchParams(window.location.search).get("run");
if (bootRunId) openRun(bootRunId);
