// Recent searches kept in this browser, newest first.
// RecentSearch = { title, lang, runId: string | null, at: ISO string }
export const RECENT_KEY = "wikigraph.recentSearches";
export const RECENT_MAX = 10;

export function readRecent(storage) {
  try {
    const list = JSON.parse(storage.getItem(RECENT_KEY) ?? "[]");
    return Array.isArray(list) ? list.filter((r) => r && typeof r.title === "string" && typeof r.lang === "string") : [];
  } catch {
    return [];
  }
}

// Moves the article to the top. A later search keeps the graph it already has.
function record(storage, { title, lang, runId }, at) {
  const all = readRecent(storage);
  const same = (r) => r.title === title && r.lang === lang;
  const before = all.find(same);
  const entry = { title, lang, runId: runId ?? before?.runId ?? null, at };
  const list = [entry, ...all.filter((r) => !same(r))].slice(0, RECENT_MAX);
  try {
    storage.setItem(RECENT_KEY, JSON.stringify(list));
  } catch {
    // Storage full or blocked: the list just does not grow.
  }
  return list;
}

export function recordSearch(storage, { title, lang }, at = new Date().toISOString()) {
  return record(storage, { title, lang, runId: null }, at);
}

export function recordGraph(storage, { title, lang, runId }, at = new Date().toISOString()) {
  return record(storage, { title, lang, runId }, at);
}
