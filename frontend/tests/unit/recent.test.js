import test from "node:test";
import assert from "node:assert/strict";

import { readRecent, recordGraph, recordSearch, RECENT_KEY } from "../../src/recent.js";

function memoryStorage(initial = {}) {
  const items = new Map(Object.entries(initial));
  return { getItem: (k) => items.get(k) ?? null, setItem: (k, v) => items.set(k, String(v)) };
}

const titles = (list) => list.map((r) => `${r.title}/${r.lang}`);

test("recent searches list the newest first and move a repeat to the top", () => {
  const storage = memoryStorage();
  recordSearch(storage, { title: "Madrid", lang: "es" }, "2026-01-01");
  recordSearch(storage, { title: "Berlin", lang: "en" }, "2026-01-02");
  recordSearch(storage, { title: "Madrid", lang: "en" }, "2026-01-03");
  recordSearch(storage, { title: "Madrid", lang: "es" }, "2026-01-04");

  assert.deepEqual(titles(readRecent(storage)), ["Madrid/es", "Madrid/en", "Berlin/en"]);
  assert.equal(readRecent(storage)[0].at, "2026-01-04");
});

test("recent searches keep the ten newest", () => {
  const storage = memoryStorage();
  for (let i = 1; i <= 12; i++) recordSearch(storage, { title: `T${i}`, lang: "es" });

  const list = readRecent(storage);
  assert.equal(list.length, 10);
  assert.equal(list[0].title, "T12");
  assert.equal(list.at(-1).title, "T3");
});

test("a created graph stays on its entry when the article is searched again", () => {
  const storage = memoryStorage();
  recordSearch(storage, { title: "Madrid", lang: "es" });
  recordGraph(storage, { title: "Madrid", lang: "es", runId: "run-1" });
  recordSearch(storage, { title: "Roma", lang: "es" });
  recordSearch(storage, { title: "Madrid", lang: "es" });

  const [madrid, roma] = readRecent(storage);
  assert.deepEqual([madrid.title, madrid.runId], ["Madrid", "run-1"]);
  assert.deepEqual([roma.title, roma.runId], ["Roma", null]);

  recordGraph(storage, { title: "Madrid", lang: "es", runId: "run-2" });
  assert.equal(readRecent(storage)[0].runId, "run-2");
});

test("unreadable storage reads as no recent searches", () => {
  assert.deepEqual(readRecent(memoryStorage({ [RECENT_KEY]: "{not json" })), []);
  assert.deepEqual(readRecent(memoryStorage({ [RECENT_KEY]: '{"title":"x"}' })), []);
  const full = { getItem: () => null, setItem: () => { throw new Error("QuotaExceededError"); } };
  assert.doesNotThrow(() => recordSearch(full, { title: "Madrid", lang: "es" }));
});
