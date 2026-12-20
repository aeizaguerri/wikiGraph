import test from "node:test";
import assert from "node:assert/strict";

import {
  buildPreview, MAX_NODES, NetworkError, NotFoundError, parseSeed, preferredEdition, suggest,
} from "../../src/wikipedia.js";

// A Wikipedia API that answers opensearch and parse from in-memory pages.
// pages: { [title]: string[] (lead links) | { redirect: title } }
function fakeWikipedia({ pages = {}, failing = new Set(), search = {} } = {}) {
  const requests = [];
  const fetch = async (url) => {
    requests.push(url);
    const params = new URL(url).searchParams;
    const json = (body) => ({ ok: true, status: 200, json: async () => body });
    if (params.get("action") === "opensearch") {
      const query = params.get("search");
      return json([query, search[query] ?? [], [], []]);
    }
    let title = params.get("page");
    if (failing.has(title)) throw new TypeError("Failed to fetch");
    if (pages[title]?.redirect) title = pages[title].redirect;
    if (!(title in pages)) return json({ error: { code: "missingtitle", info: "missing" } });
    const anchors = pages[title].map((link) => `<a href="/wiki/${encodeURIComponent(link.replace(/ /g, "_"))}">x</a>`);
    return json({ parse: { title, text: `<div class="mw-parser-output"><p>${anchors.join(" ")}</p></div>` } });
  };
  return { fetch, requests };
}

// Enough of DOMParser for lead-section anchors: hrefs of links inside <p>.
function parseHtml(html) {
  const hrefs = [...html.matchAll(/<p>(.*?)<\/p>/gs)]
    .flatMap(([, p]) => [...p.matchAll(/href="([^"]+)"/g)].map(([, href]) => href));
  return {
    querySelectorAll: () => hrefs.filter((h) => h.startsWith("/wiki/")).map((href) => ({ getAttribute: () => href })),
  };
}

const titles = (prefix, n) => Array.from({ length: n }, (_, i) => `${prefix} ${i + 1}`);
const byDepth = (preview) => preview.nodes.reduce((counts, n) => {
  counts[n.depth] = (counts[n.depth] ?? 0) + 1;
  return counts;
}, {});

test("parseSeed tells titles, article links and other links apart", () => {
  assert.deepEqual(parseSeed("   "), { kind: "empty" });
  assert.deepEqual(parseSeed(" Apache Spark "), { kind: "title", title: "Apache Spark" });
  assert.deepEqual(parseSeed("https://es.wikipedia.org/wiki/Biolog%C3%ADa_marina"), { kind: "url", title: "Biología marina", lang: "es" });
  assert.deepEqual(parseSeed("en.m.wikipedia.org/wiki/Graph_theory#History"), { kind: "url", title: "Graph theory", lang: "en" });
  assert.deepEqual(parseSeed("HTTPS://EN.WIKIPEDIA.ORG/wiki/Berlin"), { kind: "url", title: "Berlin", lang: "en" });
  for (const raw of [
    "https://fr.wikipedia.org/wiki/Paris",
    "https://es.wikipedia.org/wiki/Especial:Buscar",
    "https://es.wikipedia.org/w/index.php?title=Madrid",
    "https://example.com/wiki/Madrid",
    "www.google.com",
    "https://es.wikipedia.org/wiki/%E0%A4%A",
  ]) {
    assert.deepEqual(parseSeed(raw), { kind: "invalid-url" }, raw);
  }
});

test("preferredEdition takes the first Spanish or English browser language", () => {
  assert.equal(preferredEdition(["es-ES", "en"]), "es");
  assert.equal(preferredEdition(["fr-FR", "es-MX", "en"]), "es");
  assert.equal(preferredEdition(["en-GB", "es"]), "en");
  assert.equal(preferredEdition(["de-DE"]), "en");
  assert.equal(preferredEdition([]), "en");
});

test("suggest asks one edition for article titles", async () => {
  const wiki = fakeWikipedia({ search: { Berl: ["Berlín", "Berlín Este"] } });
  assert.deepEqual(await suggest("es", "Berl", { fetch: wiki.fetch }), ["Berlín", "Berlín Este"]);
  const url = new URL(wiki.requests[0]);
  assert.equal(url.host, "es.wikipedia.org");
  assert.equal(url.searchParams.get("namespace"), "0");
});

test("suggest reports an unreachable or failing Wikipedia as NetworkError", async () => {
  const offline = async () => { throw new TypeError("Failed to fetch"); };
  await assert.rejects(suggest("en", "x", { fetch: offline }), NetworkError);
  const failing = async () => ({ ok: false, status: 503, json: async () => ({}) });
  await assert.rejects(suggest("en", "x", { fetch: failing }), NetworkError);
});

test("buildPreview fills each ring to its budget and stops at 40 articles", async () => {
  const pages = { Seed: titles("A", 15) };
  for (const a of titles("A", 15)) pages[a] = titles(`${a} child`, 5);
  for (const a of titles("A", 15)) for (const b of titles(`${a} child`, 5)) pages[b] = titles(`${b} leaf`, 5);
  const wiki = fakeWikipedia({ pages });

  const preview = await buildPreview("es", "Seed", () => {}, { fetch: wiki.fetch, parseHtml });

  assert.deepEqual(byDepth(preview), { 0: 1, 1: 12, 2: 18, 3: 9 });
  assert.equal(preview.nodes.length, MAX_NODES);
  assert.equal(preview.complete, true);
  // Depth 2 comes from the first six depth-1 articles, three links each.
  const parents2 = new Set(preview.nodes.filter((n) => n.depth === 2).map((n) => n.parent));
  assert.deepEqual([...parents2], titles("A", 6));
  for (const node of preview.nodes.slice(1)) {
    assert.ok(preview.nodes.some((p) => p.id === node.parent && p.depth === node.depth - 1), node.id);
  }
});

test("buildPreview keeps each article once and skips namespaced links", async () => {
  const wiki = fakeWikipedia({
    pages: {
      Seed: ["A", "A", "Categoría:Ciudades", "B"],
      A: ["Seed", "B", "C"],
      B: ["C", "D"],
      C: [], D: [],
    },
  });

  const preview = await buildPreview("es", "Seed", () => {}, { fetch: wiki.fetch, parseHtml });

  assert.deepEqual(preview.nodes, [
    { id: "Seed", depth: 0, parent: null },
    { id: "A", depth: 1, parent: "Seed" },
    { id: "B", depth: 1, parent: "Seed" },
    { id: "C", depth: 2, parent: "A" },
    { id: "D", depth: 2, parent: "B" },
  ]);
});

test("buildPreview shows each ring as it lands and names the article as Wikipedia does", async () => {
  const wiki = fakeWikipedia({ pages: { madrid: { redirect: "Madrid" }, Madrid: ["España"], España: ["Europa"], Europa: ["Tierra"], Tierra: [] } });
  const updates = [];

  const preview = await buildPreview("es", "madrid", (p) => updates.push(p), { fetch: wiki.fetch, parseHtml });

  assert.equal(preview.title, "Madrid");
  assert.equal(preview.lang, "es");
  assert.deepEqual(updates.map((u) => [u.nodes.length, u.complete]), [[2, false], [3, false], [4, true]]);
});

test("buildPreview fails on the seed but skips a deeper article it cannot load", async () => {
  const wiki = fakeWikipedia({ pages: { Seed: ["A", "B"], B: ["C"], C: [] }, failing: new Set(["A", "Offline"]) });

  const preview = await buildPreview("en", "Seed", () => {}, { fetch: wiki.fetch, parseHtml });
  assert.deepEqual(preview.nodes.map((n) => n.id), ["Seed", "A", "B", "C"]);

  await assert.rejects(buildPreview("en", "Nowhere", () => {}, { fetch: wiki.fetch, parseHtml }), NotFoundError);
  await assert.rejects(buildPreview("en", "Offline", () => {}, { fetch: wiki.fetch, parseHtml }), NetworkError);
});

test("buildPreview stops updating once aborted", async () => {
  const wiki = fakeWikipedia({ pages: { Seed: ["A"], A: ["B"], B: [] } });
  const abort = new AbortController();
  const updates = [];

  await buildPreview("es", "Seed", (p) => {
    updates.push(p);
    abort.abort();
  }, { fetch: wiki.fetch, parseHtml, signal: abort.signal });

  assert.equal(updates.length, 1);
});
