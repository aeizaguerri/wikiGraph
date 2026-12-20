// Wikipedia from the browser, for the landing preview. Best effort: the
// backend stays the authority on whether an article exists.
//
// Seed    = { kind: "empty" } | { kind: "title", title }
//         | { kind: "url", title, lang } | { kind: "invalid-url" }
// Preview = { title, lang, nodes: Node[], complete: boolean }
// Node    = { id: string (article title), depth: 0..3, parent: string | null }
export const MAX_NODES = 40;
// Budget per ring: up to 12 links of the seed, then up to 3 new links from
// each of the first 6 depth-1 articles, then from the first 3 depth-2 ones.
const RING_PLAN = [
  null,
  { parents: 1, perParent: 12 },
  { parents: 6, perParent: 3 },
  { parents: 3, perParent: 3 },
];

export class NetworkError extends Error {}
export class NotFoundError extends Error {}

const browserFetch = (...args) => fetch(...args);
const browserParseHtml = (html) => new DOMParser().parseFromString(html, "text/html");

// The reader's edition: the first es* or en* browser language, else English.
export function preferredEdition(languages) {
  const found = languages.map((l) => l.slice(0, 2).toLowerCase()).find((l) => l === "es" || l === "en");
  return found ?? "en";
}

export function parseSeed(raw) {
  const text = raw.trim();
  if (!text) return { kind: "empty" };
  const looksLikeUrl = /^(https?:\/\/|www\.)/i.test(text) || /^[\w-]+(\.m)?\.wikipedia\.org/i.test(text);
  if (!looksLikeUrl) return { kind: "title", title: text };
  let url;
  try {
    url = new URL(/^https?:\/\//i.test(text) ? text : `https://${text}`);
  } catch {
    return { kind: "invalid-url" };
  }
  const host = url.hostname.match(/^(es|en)(\.m)?\.wikipedia\.org$/i);
  const path = url.pathname.match(/^\/wiki\/(.+)$/);
  if (!host || !path) return { kind: "invalid-url" };
  let title;
  try {
    title = decodeURIComponent(path[1]).replace(/_/g, " ").trim();
  } catch {
    return { kind: "invalid-url" };
  }
  if (!title || title.includes(":")) return { kind: "invalid-url" };
  return { kind: "url", title, lang: host[1].toLowerCase() };
}

async function api(lang, params, { fetch = browserFetch, signal } = {}) {
  const url = new URL(`https://${lang}.wikipedia.org/w/api.php`);
  for (const [k, v] of Object.entries({ format: "json", formatversion: "2", origin: "*", ...params })) {
    url.searchParams.set(k, v);
  }
  let response;
  try {
    response = await fetch(url, { signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return await response.json();
  } catch (error) {
    throw new NetworkError(error.message);
  }
}

export async function suggest(lang, query, options) {
  const data = await api(lang, {
    action: "opensearch",
    search: query,
    limit: "6",
    namespace: "0",
    redirects: "resolve",
  }, options);
  return data[1] ?? [];
}

// Links from the lead section, in reading order, deduplicated.
async function leadLinks(lang, title, { parseHtml = browserParseHtml, ...options }) {
  const data = await api(lang, {
    action: "parse",
    page: title,
    prop: "text",
    section: "0",
    redirects: "1",
    disablelimitreport: "1",
  }, options);
  if (data.error) {
    if (data.error.code === "missingtitle" || data.error.code === "invalidtitle") {
      throw new NotFoundError(title);
    }
    throw new NetworkError(data.error.info);
  }
  const doc = parseHtml(data.parse.text);
  const links = new Set();
  for (const a of doc.querySelectorAll(".mw-parser-output > p a[href^='/wiki/']")) {
    const raw = a.getAttribute("href").slice("/wiki/".length).split("#")[0];
    let linked;
    try {
      linked = decodeURIComponent(raw).replace(/_/g, " ");
    } catch {
      continue;
    }
    if (linked && !linked.includes(":")) links.add(linked);
  }
  return { title: data.parse.title, links: [...links] };
}

// Builds the preview ring by ring and calls onUpdate(preview) after each
// ring lands, so depth 1 shows before depths 2 and 3 arrive. Throws
// NotFoundError or NetworkError for the seed itself. A deeper article that
// fails is skipped: its ring just has fewer nodes.
export async function buildPreview(lang, title, onUpdate, options = {}) {
  const { signal } = options;
  const seed = await leadLinks(lang, title, options);
  const nodes = [{ id: seed.title, depth: 0, parent: null }];
  const ids = new Set([seed.title]);
  const snapshot = (complete) => ({ title: seed.title, lang, nodes: [...nodes], complete });
  let parents = [seed];
  for (let depth = 1; depth <= 3; depth++) {
    const plan = RING_PLAN[depth];
    const ring = [];
    for (const parent of parents.slice(0, plan.parents)) {
      let added = 0;
      for (const link of parent.links) {
        if (added >= plan.perParent || nodes.length >= MAX_NODES) break;
        if (ids.has(link)) continue;
        ids.add(link);
        nodes.push({ id: link, depth, parent: parent.title });
        ring.push(link);
        added++;
      }
    }
    if (signal?.aborted) return snapshot(false);
    if (depth === 3) break;
    onUpdate(snapshot(false));
    const next = RING_PLAN[depth + 1];
    const settled = await Promise.allSettled(
      ring.slice(0, next.parents).map((t) => leadLinks(lang, t, options)),
    );
    if (signal?.aborted) return snapshot(false);
    // Keep the ring's own title: a redirect must not detach its children.
    parents = settled.flatMap((s, i) => (s.status === "fulfilled" ? [{ ...s.value, title: ring[i] }] : []));
  }
  const preview = snapshot(true);
  onUpdate(preview);
  return preview;
}
