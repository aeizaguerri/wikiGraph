// Landing controller. The preview is best effort, so Create graph never waits
// for it: the backend stays the authority on whether the article exists.
//
// Suggestion = { title, lang }
// state.status, rendered to data-state on the landing root:
//   empty | searching | suggestions | not-found | invalid-url
//   | loading | ready | creating | network-error
import { createPreviewGraph } from "./preview-graph.js";
import { readRecent, recordGraph, recordSearch } from "./recent.js";
import { buildPreview, NotFoundError, parseSeed, preferredEdition, suggest } from "./wikipedia.js";

export const CAP_MIN = 1;
export const CAP_MAX = 5000;
export const DEFAULT_CAP = CAP_MAX;

export function clampCap(raw) {
  const parsed = Number.parseInt(raw, 10);
  if (Number.isNaN(parsed)) return DEFAULT_CAP;
  return Math.min(CAP_MAX, Math.max(CAP_MIN, parsed));
}

const EDITION = { es: "Español", en: "English" };
const DEPTH_HELP = {
  1: "The article and the articles it links to",
  2: "Also the articles those link to",
  3: "One more step out. The largest graph, slowest to build",
};
const MESSAGE = {
  searching: () => "Searching Wikipedia",
  loading: () => "Loading links",
  "not-found": (query) => `No article called "${query}" in Spanish or English Wikipedia`,
  "invalid-url": () => "Not a Wikipedia article link. Try es.wikipedia.org/wiki/Madrid",
  "network-error": () => "Can't reach Wikipedia. Check your connection and try again",
};
const ERRORS = new Set(["not-found", "invalid-url", "network-error"]);
const SEARCH_DELAY_MS = 200;

function browserStorage() {
  try {
    localStorage.getItem("");
    return localStorage;
  } catch {
    const memory = new Map();
    return { getItem: (k) => memory.get(k) ?? null, setItem: (k, v) => memory.set(k, v) };
  }
}

export function createLauncher(form, onLaunch) {
  const $ = (id) => document.getElementById(id);
  const landing = $("landing-view");
  const seed = $("launch-seed");
  const list = $("launch-suggestions");
  const message = $("launch-message");
  const submit = $("launch-submit");
  const progressLine = $("launch-progress");
  const errorLine = $("launch-error");
  const previewEmpty = $("preview-empty");
  const caption = $("preview-caption");
  const depthPanel = $("launch-depth");
  const depthHelp = $("depth-help");
  const recent = $("recent");
  const recentList = $("recent-list");
  const graph = createPreviewGraph($("preview-graph"));
  const storage = browserStorage();
  const preferred = preferredEdition(navigator.languages ?? [navigator.language]);
  const other = preferred === "es" ? "en" : "es";

  const state = {
    status: "empty",
    depth: 3,
    query: "", // the text the message talks about
    options: [], // Suggestion[]
    active: -1,
    article: null, // the Suggestion being previewed
    preview: null, // the Preview on screen
    resume: "empty", // the status a failed create returns to
    progress: null, // { crawled, discovered }
    error: null, // the backend's answer to a failed create
  };
  let searchTimer = 0;
  let searchAbort = null;
  let previewAbort = null;

  const idle = () => (state.preview ? "ready" : "empty");

  function set(patch) {
    Object.assign(state, patch);
    // A failed lookup must not leave the previous article's graph on screen.
    if (state.status === "not-found" || state.status === "invalid-url") {
      previewAbort?.abort();
      state.preview = null;
      state.article = null;
    }
    render();
  }

  function render() {
    landing.dataset.state = state.status;
    graph.setPreview(state.preview);

    const open = state.status === "suggestions";
    list.hidden = !open;
    seed.setAttribute("aria-expanded", String(open));
    list.replaceChildren(...(open ? state.options : []).map((option, i) => {
      const item = document.createElement("li");
      item.id = `launch-suggestion-${i}`;
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", String(i === state.active));
      const title = document.createElement("span");
      title.className = "landing-option-title";
      title.textContent = option.title;
      const meta = document.createElement("span");
      meta.className = "landing-option-meta";
      meta.textContent = EDITION[option.lang];
      item.append(title, meta);
      item.addEventListener("mousedown", (event) => {
        event.preventDefault();
        choose(option);
      });
      return item;
    }));
    if (open && state.active >= 0) seed.setAttribute("aria-activedescendant", `launch-suggestion-${state.active}`);
    else seed.removeAttribute("aria-activedescendant");

    const text = MESSAGE[state.status]?.(state.query) ?? "";
    message.textContent = text;
    message.hidden = !text;
    message.dataset.tone = ERRORS.has(state.status) ? "error" : "info";
    seed.setAttribute("aria-invalid", String(ERRORS.has(state.status)));

    const creating = state.status === "creating";
    submit.disabled = creating;
    form.setAttribute("aria-busy", String(creating));
    submit.textContent = creating ? "Creating graph…" : "Create graph";
    progressLine.hidden = !state.progress;
    progressLine.textContent = state.progress
      ? `Crawled ${state.progress.crawled} · Discovered ${state.progress.discovered}`
      : "";
    errorLine.hidden = !state.error;
    errorLine.textContent = state.error ?? "";

    const preview = state.preview;
    previewEmpty.hidden = !!preview;
    caption.hidden = !preview;
    depthPanel.hidden = !preview;
    depthHelp.textContent = DEPTH_HELP[state.depth];
    if (preview) {
      const host = `${preview.lang}.wikipedia.org`;
      const count = graph.count(state.depth);
      caption.textContent = preview.complete
        ? `${host} · ${count} articles from lead sections. The full graph follows every link`
        : `${host} · ${count} articles so far`;
    }
    renderRecent();
  }

  function renderRecent() {
    const items = readRecent(storage);
    recent.hidden = items.length === 0;
    recentList.replaceChildren(...items.map((entry, i) => {
      const item = document.createElement("li");
      item.style.setProperty("--i", i);
      const button = document.createElement("button");
      button.type = "button";
      const title = document.createElement("span");
      title.className = "landing-recent-title";
      title.textContent = entry.title;
      const meta = document.createElement("span");
      meta.className = "landing-recent-meta";
      meta.textContent = entry.runId ? `${EDITION[entry.lang]} · graph created` : EDITION[entry.lang];
      button.append(title, meta);
      button.addEventListener("click", () => {
        if (entry.runId) window.location.assign(`/?run=${encodeURIComponent(entry.runId)}`);
        else choose({ title: entry.title, lang: entry.lang });
      });
      item.append(button);
      return item;
    }));
  }

  function cancelSearch() {
    clearTimeout(searchTimer);
    searchAbort?.abort();
  }

  function onInput() {
    cancelSearch();
    previewAbort?.abort();
    state.error = null;
    const parsed = parseSeed(seed.value);
    state.query = seed.value.trim();
    if (parsed.kind === "empty") {
      return set({ status: "empty", options: [], active: -1, preview: null, article: null });
    }
    if (parsed.kind === "invalid-url") return set({ status: "invalid-url", options: [], active: -1 });
    if (parsed.kind === "url") return choose({ title: parsed.title, lang: parsed.lang }, { keepText: true });
    searchTimer = setTimeout(() => search(parsed.title), SEARCH_DELAY_MS);
  }

  // Both editions at once: up to five from the reader's edition, then up to
  // three from the other one.
  async function search(query) {
    const abort = (searchAbort = new AbortController());
    set({ status: "searching", options: [], active: -1 });
    const [first, second] = await Promise.allSettled([
      suggest(preferred, query, { signal: abort.signal }),
      suggest(other, query, { signal: abort.signal }),
    ]);
    if (abort.signal.aborted) return;
    if (first.status === "rejected" && second.status === "rejected") {
      return set({ status: "network-error", options: [] });
    }
    const options = [
      ...(first.value ?? []).slice(0, 5).map((title) => ({ title, lang: preferred })),
      ...(second.value ?? []).slice(0, 3).map((title) => ({ title, lang: other })),
    ];
    set({ status: options.length ? "suggestions" : "not-found", options, active: -1 });
  }

  async function choose(option, { keepText = false } = {}) {
    cancelSearch();
    previewAbort?.abort();
    const abort = (previewAbort = new AbortController());
    if (!keepText) seed.value = option.title;
    state.query = option.title;
    state.error = null;
    set({ status: "loading", options: [], active: -1, article: option, preview: null });
    try {
      await buildPreview(option.lang, option.title, (preview) => {
        if (abort.signal.aborted) return;
        state.preview = preview;
        if (state.status === "loading") {
          state.status = "ready";
          recordSearch(storage, { title: preview.title, lang: preview.lang });
        }
        render();
      }, { signal: abort.signal });
    } catch (error) {
      if (abort.signal.aborted) return;
      set({ status: error instanceof NotFoundError ? "not-found" : "network-error", preview: null });
    }
  }

  // The edition and title of what the field holds: a pasted link carries its
  // edition, a previewed article keeps its own, anything else is looked up
  // in the reader's edition.
  function target(parsed) {
    if (parsed.kind === "url") return { title: parsed.title, lang: parsed.lang };
    const typed = parsed.title.toLowerCase();
    const shown = [state.article?.title, state.preview?.title].some((t) => t?.toLowerCase() === typed);
    if (shown) return { title: state.preview?.title ?? state.article.title, lang: state.article.lang };
    return { title: parsed.title, lang: preferred };
  }

  seed.addEventListener("input", onInput);
  seed.addEventListener("keydown", (event) => {
    if (state.status !== "suggestions") return;
    const n = state.options.length;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      set({ active: (state.active + 1) % n });
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      set({ active: (state.active - 1 + n) % n });
    } else if (event.key === "Enter" && state.active >= 0) {
      event.preventDefault();
      choose(state.options[state.active]);
    } else if (event.key === "Escape") {
      set({ status: idle(), options: [], active: -1 });
    }
  });
  seed.addEventListener("blur", () => {
    if (state.status === "suggestions") set({ status: idle(), options: [], active: -1 });
  });

  for (const input of depthPanel.querySelectorAll("input[name=depth]")) {
    input.addEventListener("change", () => {
      state.depth = Number(input.value);
      graph.setDepth(state.depth);
      render();
    });
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (state.status === "creating") return;
    const parsed = parseSeed(seed.value);
    if (parsed.kind === "empty") {
      seed.focus();
      return;
    }
    if (parsed.kind === "invalid-url") {
      cancelSearch();
      set({ status: "invalid-url", options: [], active: -1 });
      return;
    }
    cancelSearch();
    const { title, lang } = target(parsed);
    const resume = state.status === "searching" || state.status === "suggestions" ? idle() : state.status;
    // The lock renders immediately: a double submit can't create two graphs.
    set({ status: "creating", resume, options: [], active: -1, error: null, progress: null });
    try {
      const outcome = await onLaunch({ seed: seed.value.trim(), depth: state.depth, language: lang, nodeCap: DEFAULT_CAP });
      if (outcome.error) return set({ status: resume, error: outcome.error });
      recordGraph(storage, { title, lang, runId: outcome.runId });
      set({ progress: { crawled: 0, discovered: 0 } });
    } catch (error) {
      set({ status: resume, error: `The request failed (${error.message})` });
    }
  });

  function updateProgress(data) {
    set({ progress: data });
  }

  // Failures surface in the form and release it for another try.
  function fail(text) {
    set({ status: state.resume, progress: null, error: text });
  }

  // Completion resets the form for the next graph.
  function complete() {
    seed.value = "";
    set({ status: "empty", query: "", preview: null, article: null, progress: null, error: null });
  }

  graph.setDepth(state.depth);
  render();
  return { open: () => seed.focus(), close() {}, updateProgress, fail, complete };
}
