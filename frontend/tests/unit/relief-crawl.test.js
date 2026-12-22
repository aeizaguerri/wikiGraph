import test from "node:test";
import assert from "node:assert/strict";

import { createCrawl } from "../../src/relief-crawl.js";

function seeded(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

function makeGraph() {
  const titles = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J"];
  const links = [
    [1, 2, 3],
    [0, 2, 3, 4, 5, 6, 7],
    [0, 1, 3, 4, 5],
    [0, 1, 2],
    [1, 2],
    [1, 2],
    [1],
    [1],
    [],
    [],
  ];
  return { titles, links, seeds: [0] };
}

const ROOM = { rx: 110, ry: 90 };
const CAP = 12;

function tick(crawl, seconds, options = {}) {
  for (let elapsed = 0; elapsed < seconds; elapsed += 1 / 60) {
    crawl.tick(1 / 60, { room: ROOM, cap: CAP, ...options });
  }
}

test("the first seed is a listed seed and every edge is a real Wikipedia link", () => {
  const graph = makeGraph();
  const crawl = createCrawl(graph, { random: seeded(7) });
  assert.ok(graph.seeds.includes(crawl.seed));
  tick(crawl, 8);
  assert.ok(crawl.nodes.length > 1);
  assert.ok(crawl.edges.length > 0);
  for (const edge of crawl.edges) {
    const { a, b } = edge;
    assert.notEqual(a.id, b.id);
    assert.ok(graph.links[a.id].includes(b.id) || graph.links[b.id].includes(a.id));
  }
});

test("the crawl never grows past its node cap", () => {
  const graph = makeGraph();
  const crawl = createCrawl(graph, { random: seeded(3) });
  for (let i = 0; i < 1200; i++) {
    crawl.tick(1 / 60, { room: ROOM, cap: 4 });
    assert.ok(crawl.nodes.length <= 4);
  }
});

test("every node stays inside the room", () => {
  const graph = makeGraph();
  const crawl = createCrawl(graph, { random: seeded(11) });
  for (let i = 0; i < 900; i++) {
    crawl.tick(1 / 60, { room: ROOM, cap: CAP });
    for (const node of crawl.nodes) {
      assert.ok(Math.abs(node.x) <= ROOM.rx + 1e-9);
      assert.ok(Math.abs(node.y) <= ROOM.ry + 1e-9);
    }
  }
});

test("hold keeps the graph and releasing it moves to a seed from the previous graph", () => {
  const graph = makeGraph();
  const crawl = createCrawl(graph, { random: seeded(5) });
  let guard = 0;
  while (crawl.phase !== "hold" && guard++ < 3000) {
    crawl.tick(1 / 60, { room: ROOM, cap: CAP });
  }
  assert.equal(crawl.phase, "hold");
  const heldIds = crawl.nodes.map((node) => node.id);
  const heldSeed = crawl.seed;
  tick(crawl, 15, { hold: true });
  assert.equal(crawl.phase, "hold");
  assert.equal(crawl.seed, heldSeed);
  assert.deepEqual(crawl.nodes.map((node) => node.id), heldIds);

  guard = 0;
  while (crawl.seed === heldSeed && guard++ < 3000) {
    crawl.tick(1 / 60, { room: ROOM, cap: CAP });
  }
  assert.notEqual(crawl.seed, heldSeed);
  assert.ok(heldIds.includes(crawl.seed));
});

test("stay never leaves the current graph", () => {
  const graph = makeGraph();
  const crawl = createCrawl(graph, { random: seeded(9) });
  let guard = 0;
  while (crawl.phase !== "hold" && guard++ < 3000) {
    crawl.tick(1 / 60, { room: ROOM, cap: CAP, stay: true });
  }
  const seed = crawl.seed;
  for (let i = 0; i < 2400; i++) {
    crawl.tick(1 / 60, { room: ROOM, cap: CAP, stay: true });
    assert.equal(crawl.phase, "hold");
    assert.equal(crawl.seed, seed);
  }
});
